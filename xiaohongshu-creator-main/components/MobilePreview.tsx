
import React, { useState, useRef, useMemo, useEffect } from 'react';
import { Signal, Wifi, Battery, ChevronLeft, Share2, Plus, Heart, Star, MessageCircle, Edit3, Camera, Loader2, Send, Save, QrCode, CheckCircle2, Download, Trash2, X, FilePlus, AlertCircle, FolderPlus, Folder, Filter, MoreVertical, Pencil, Check, DownloadCloud, Image as ImageIcon, MoreHorizontal, Layers, RotateCcw, MapPin, Lock, Type, Search, CheckSquare } from 'lucide-react';
import { NoteDraft, PublishedRecord, User } from '../types';
import { publishToXHS } from '../services/publishService';
import Toast, { ToastState } from './Toast';

const DEFAULT_NOTE_IMAGE = "https://images.unsplash.com/photo-1518133910546-b6c2fb7d79e3?auto=format&fit=max&w=1000&q=80";

const getCharacterCount = (str: string) => {
  if (!str) return 0;
  let len = 0;
  for (let i = 0; i < str.length; i++) {
    const code = str.charCodeAt(i);
    if (code >= 0 && code <= 127) {
      len += 0.5;
    } else {
      len += 1;
    }
  }
  return Math.ceil(len);
};

const cleanMarkdown = (text: string) => {
  if (!text) return "";
  return text
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/\*([^*\n]+)\*/g, "$1")
    .replace(/\*\*/g, "")
    .replace(/__/g, "")
    .replace(/^#+\s/gm, "")
    .replace(/###/g, "")
    .replace(/`/g, "")
    .trim();
};

const stripFieldLabel = (text: string, field: 'title' | 'content') => {
  if (!text) return "";
  const pattern = field === 'title'
    ? /^(?:标题|title)\s*[:：]\s*/i
    : /^(?:正文|内容|content)\s*[:：]\s*/i;
  return text.replace(pattern, "").trim();
};

const normalizeForComparison = (text: string) => {
  return cleanMarkdown(text)
    .replace(/[：:]/g, '')
    .replace(/\s+/g, '')
    .trim();
};

const removeDuplicatedLeadingTitle = (title: string, bodyLines: string[]) => {
  if (!title || bodyLines.length === 0) return bodyLines;

  const normalizedTitle = normalizeForComparison(title);
  let lines = [...bodyLines];

  while (lines.length > 0) {
    const firstLine = stripFieldLabel(lines[0], 'content');
    const normalizedFirstLine = normalizeForComparison(firstLine);

    if (!normalizedFirstLine) {
      lines = lines.slice(1);
      continue;
    }

    if (
      normalizedFirstLine === normalizedTitle ||
      normalizedFirstLine.startsWith(normalizedTitle)
    ) {
      const cleanedFirstLine = cleanMarkdown(firstLine).trim();
      const cleanedTitle = cleanMarkdown(title).trim();

      if (cleanedFirstLine === cleanedTitle) {
        lines = lines.slice(1);
        continue;
      }

      const remainder = cleanedFirstLine.slice(cleanedTitle.length).trim();
      lines[0] = remainder;
    }

    break;
  }

  return lines.filter((line, index) => index !== 0 || line.trim());
};

const parseNoteContent = (text: string) => {
  const normalized = (text || "").replace(/\r\n/g, "\n").trim();
  if (!normalized) return { title: "", body: "" };

  const lines = normalized.split('\n');
  const titleIndex = lines.findIndex(line => line.trim());

  if (titleIndex === -1) return { title: "", body: "" };

  const rawTitle = stripFieldLabel(lines[titleIndex].trim(), 'title');
  const title = cleanMarkdown(rawTitle);

  let bodyLines = lines.slice(titleIndex + 1);
  if (bodyLines.length > 0) {
    const firstBodyLineIndex = bodyLines.findIndex(line => line.trim());
    if (firstBodyLineIndex !== -1) {
      bodyLines[firstBodyLineIndex] = stripFieldLabel(bodyLines[firstBodyLineIndex].trim(), 'content');
    }
  }
  bodyLines = removeDuplicatedLeadingTitle(title, bodyLines);

  return {
    title,
    body: cleanMarkdown(bodyLines.join('\n')).trim()
  };
};

const loadImage = (url: string): Promise<HTMLImageElement> => {
    return new Promise((resolve, reject) => {
        const img = document.createElement('img');
        img.crossOrigin = 'Anonymous'; 
        img.onload = () => resolve(img);
        img.onerror = () => {
             const proxyUrl = `https://corsproxy.io/?${encodeURIComponent(url)}`;
             const fallbackImg = document.createElement('img');
             fallbackImg.crossOrigin = 'Anonymous';
             fallbackImg.onload = () => resolve(fallbackImg);
             fallbackImg.onerror = reject;
             fallbackImg.src = proxyUrl;
        };
        img.src = url;
    });
};

const generateShareCard = async (record: PublishedRecord, username: string = '创作者'): Promise<string> => {
    const canvas = document.createElement('canvas');
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('Canvas init failed');

    // 3:4 比例 (小红书标准比例)
    const width = 1080;
    const height = 1440;
    const padding = 60;

    const coverUrl = record.coverImage || record.imageUrls?.[0] || DEFAULT_NOTE_IMAGE;
    let coverImg, qrImg;

    try {
        [coverImg, qrImg] = await Promise.all([
            loadImage(coverUrl),
            loadImage(record.qrCodeUrl)
        ]);
    } catch (e) {
        throw new Error("图片资源加载失败，请检查网络");
    }

    canvas.width = width;
    canvas.height = height;

    ctx.fillStyle = '#FFFFFF';
    ctx.fillRect(0, 0, width, height);

    // 图片区域占比约 70%
    const imageAreaHeight = 1000;
    ctx.fillStyle = '#F8F8F8';
    ctx.fillRect(0, 0, width, imageAreaHeight);

    const imgRatio = coverImg.width / coverImg.height;
    const targetRatio = width / imageAreaHeight;
    let renderW, renderH, offsetX, offsetY;

    // 保持图片完整显示
    if (imgRatio > targetRatio) {
        renderW = width;
        renderH = width / imgRatio;
        offsetX = 0;
        offsetY = (imageAreaHeight - renderH) / 2;
    } else {
        renderH = imageAreaHeight;
        renderW = imageAreaHeight * imgRatio;
        offsetX = (width - renderW) / 2;
        offsetY = 0;
    }

    ctx.save();
    ctx.beginPath();
    ctx.rect(0, 0, width, imageAreaHeight);
    ctx.clip();
    ctx.drawImage(coverImg, offsetX, offsetY, renderW, renderH);
    ctx.restore();

    const contentY = imageAreaHeight + 60;

    const qrSize = 200;
    const qrX = width - padding - qrSize;
    const qrY = height - padding - qrSize - 10;

    ctx.fillStyle = '#111827';
    ctx.font = 'bold 52px "PingFang SC", "Microsoft YaHei", sans-serif';
    const text = cleanMarkdown(record.title || '无标题');
    const titleMaxWidth = width - (padding * 2) - qrSize - 50;

    const words = text.split('');
    let line = '';
    let lineCount = 0;
    let titleY = contentY + 10;
    const lineHeight = 75;

    for(let n = 0; n < words.length; n++) {
        const testLine = line + words[n];
        if (ctx.measureText(testLine).width > titleMaxWidth && n > 0) {
            ctx.fillText(line, padding, titleY);
            line = words[n];
            titleY += lineHeight;
            lineCount++;
            if (lineCount >= 2) {
                 const remaining = text.substring(n);
                 if (ctx.measureText(remaining).width > titleMaxWidth) {
                     line = words[n] + '...';
                     n = words.length;
                 }
            }
            if (lineCount >= 2) break;
        } else {
            line = testLine;
        }
    }
    if (lineCount < 2) ctx.fillText(line, padding, titleY);

    const infoY = height - padding - 35;

    ctx.fillStyle = '#4B5563';
    ctx.font = 'bold 36px sans-serif';
    ctx.fillText(`@${username}`, padding, infoY);

    ctx.fillStyle = '#FF2442';
    ctx.font = 'bold 30px sans-serif';
    ctx.fillText("REDNOTE | 小红书", padding, infoY - 55);

    ctx.drawImage(qrImg, qrX, qrY, qrSize, qrSize);

    ctx.textAlign = 'center';
    ctx.fillStyle = '#9CA3AF';
    ctx.font = '24px sans-serif';
    ctx.fillText("长按扫码查看", qrX + qrSize/2, qrY + qrSize + 35);

    return canvas.toDataURL('image/png');
};

interface MobilePreviewProps {
  content: string;
  onContentChange: (newContent: string) => void;
  onCopy: () => void;
  onSaveToLibrary: (title: string, content: string, type: 'prompt' | 'note', existingId?: string, folder?: string) => void;
  drafts?: NoteDraft[];
  onDeleteDraft?: (id: string) => void;
  onDeleteDraftBatch?: (ids: string[]) => void;
  images?: string[]; 
  onImagesChange: (images: string[]) => void;
  publishedHistory?: PublishedRecord[]; 
  onSavePublished?: (record: PublishedRecord) => void; 
  onDeletePublished?: (id: string) => void; 
  onDeletePublishedBatch?: (ids: string[]) => void; 
  onFileUpload?: (files: File[]) => Promise<string[]>; 
  user?: User; 
  activeItemId: string | null;
  setActiveItemId: (id: string | null) => void;
  onNewNote?: () => void;
}

const MobilePreview: React.FC<MobilePreviewProps> = ({
  content = '', onContentChange, onSaveToLibrary,
  drafts = [], onDeleteDraft, onDeleteDraftBatch,
  images = [], onImagesChange,
  publishedHistory = [], onSavePublished, onDeletePublished, onDeletePublishedBatch,
  onFileUpload, user, activeItemId, setActiveItemId, onNewNote
}) => {
  const [activeTab, setActiveTab] = useState<'preview' | 'all'>('preview');
  const [activeFolder, setActiveFolder] = useState<string>('全部');
  const [isPublishing, setIsPublishing] = useState(false);
  const [toast, setToast] = useState<ToastState>({ show: false, message: '', type: 'success' });
  const [isSelectionMode, setIsSelectionMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set<string>());
  const [showQrModal, setShowQrModal] = useState<PublishedRecord | null>(null);
  const [showArchiveModal, setShowArchiveModal] = useState(false);
  const [newFolderName, setNewFolderName] = useState('');
  const [isDownloading, setIsDownloading] = useState(false); 
  const [isImageUploading, setIsImageUploading] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [publishingStep, setPublishingStep] = useState('');
  
  const [currentImageIndex, setCurrentImageIndex] = useState(0);
  const imageScrollRef = useRef<HTMLDivElement>(null);
  const titleTextareaRef = useRef<HTMLTextAreaElement>(null);
  const bodyTextareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  
  const safeContent = content || '';
  const { title: displayTitle, body: displayFullBody } = parseNoteContent(safeContent);

  const showToast = (msg: string, type: 'success'|'error'|'info' = 'success') => setToast({ show: true, message: msg, type });

  const mergedItems = useMemo(() => {
      const map = new Map<string, any>();
      drafts.forEach(d => map.set(String(d.id), { ...d, _type: 'draft', timestamp: d.createdAt, folder: d.folder || '默认分类' }));
      publishedHistory.forEach(p => map.set(String(p.id), { ...p, _type: 'published', timestamp: p.publishedAt, folder: p.folder || '默认分类' }));
      return Array.from(map.values()).sort((a, b) => b.timestamp - a.timestamp);
  }, [publishedHistory, drafts]);

  const activePublishedRecord = useMemo(() => {
      if (!activeItemId) return null;
      return publishedHistory.find(r => String(r.id) === String(activeItemId));
  }, [activeItemId, publishedHistory]);

  const folders = useMemo(() => {
      const set = new Set<string>(['全部']);
      mergedItems.forEach(item => { if (item.folder) set.add(item.folder); });
      return Array.from(set);
  }, [mergedItems]);

  const displayItems = useMemo(() => {
      let items = mergedItems;
      if (activeFolder !== '全部') items = items.filter(i => i.folder === activeFolder);
      if (searchQuery.trim()) {
          const q = searchQuery.toLowerCase();
          items = items.filter(i => i.title?.toLowerCase().includes(q) || i.content?.toLowerCase().includes(q));
      }
      return items;
  }, [activeTab, activeFolder, mergedItems, searchQuery]);

  useEffect(() => {
      if (titleTextareaRef.current) {
          titleTextareaRef.current.style.height = 'auto';
          titleTextareaRef.current.style.height = `${titleTextareaRef.current.scrollHeight}px`;
      }
  }, [displayTitle, activeTab]);

  const handleImageScroll = () => {
      if (imageScrollRef.current) {
          const scrollLeft = imageScrollRef.current.scrollLeft;
          const width = imageScrollRef.current.offsetWidth;
          const index = Math.round(scrollLeft / width);
          setCurrentImageIndex(index);
      }
  };

  const scrollToImage = (index: number) => {
      if (imageScrollRef.current) {
          const width = imageScrollRef.current.offsetWidth;
          imageScrollRef.current.scrollTo({ left: width * index, behavior: 'smooth' });
      }
  };

  const handleUploadWrapper = async (e: React.ChangeEvent<HTMLInputElement>) => {
      if (e.target.files && e.target.files.length > 0 && onFileUpload) {
          setIsImageUploading(true);
          showToast("正在上传图片...", "info");
          try {
              const newUrls = await onFileUpload(Array.from(e.target.files));
              const existingUserImages = images.filter(img => !img.includes('images.unsplash.com'));
              const finalImages = [...existingUserImages, ...newUrls];
              onImagesChange(finalImages);
              setTimeout(() => {
                  if (imageScrollRef.current) {
                      imageScrollRef.current.scrollTo({ left: imageScrollRef.current.scrollWidth, behavior: 'smooth' });
                      setCurrentImageIndex(finalImages.length - 1);
                  }
              }, 100);
              showToast("图片上传成功");
          } catch (err) {
              showToast("图片上传失败", "error");
          } finally {
              setIsImageUploading(false);
          }
      }
      if (fileInputRef.current) fileInputRef.current.value = '';
  };

  const handleDeleteImage = (index: number) => {
      const newImages = images.filter((_, i) => i !== index);
      onImagesChange(newImages.length > 0 ? newImages : [DEFAULT_NOTE_IMAGE]);
      if (index > 0) setCurrentImageIndex(index - 1);
      showToast("图片已删除");
  };

  const handleItemClick = (item: any) => {
      if (isSelectionMode) {
          const idStr = String(item.id);
          setSelectedIds(prev => { 
              const n = new Set(prev); 
              if(n.has(idStr)) n.delete(idStr); 
              else n.add(idStr); 
              return n; 
          });
      } else {
          setActiveItemId(String(item.id));
          setActiveTab('preview');
      }
  };

  const handleBatchDelete = () => {
      const ids: string[] = Array.from(selectedIds) as string[];
      if (ids.length === 0) return;
      
      const publishedIds: string[] = [];
      const draftIds: string[] = [];

      ids.forEach((id: string) => {
          const item = mergedItems.find((i: any) => String(i.id) === id);
          if (item) {
              if (item._type === 'published') publishedIds.push(id);
              else draftIds.push(id);
          }
      });
      
      if (publishedIds.length > 0 && onDeletePublishedBatch) onDeletePublishedBatch(publishedIds);
      if (draftIds.length > 0 && onDeleteDraftBatch) onDeleteDraftBatch(draftIds);
      
      setSelectedIds(new Set());
      setIsSelectionMode(false);
      showToast(`已删除 ${ids.length} 篇内容`);
  };

  const handleBatchArchive = () => {
      const folderToUse = newFolderName.trim() || '默认分类';
      const ids: string[] = Array.from(selectedIds) as string[];
      let count = 0;
      ids.forEach((id: string) => {
          const item = mergedItems.find((i: any) => String(i.id) === id);
          if (item) {
              if (item._type === 'draft') {
                   onSaveToLibrary(cleanMarkdown(item.title), item.content, 'note', String(item.id), folderToUse);
                   count++;
              } else if (item._type === 'published') {
                   const { _type, timestamp, ...recordData } = item;
                   onSavePublished && onSavePublished({ ...recordData, folder: folderToUse });
                   count++;
              }
          }
      });
      if (count > 0) showToast(`已将 ${count} 篇笔记移动至 "${folderToUse}"`);
      setSelectedIds(new Set());
      setIsSelectionMode(false);
      setShowArchiveModal(false);
      setNewFolderName('');
      setActiveFolder(folderToUse);
  };

  const downloadDataUrl = (dataUrl: string, filename: string) => {
      const link = document.createElement('a');
      link.href = dataUrl;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
  };

  const handleDownloadCard = async (record: PublishedRecord) => {
      try {
          const dataUrl = await generateShareCard(record, user?.username);
          downloadDataUrl(dataUrl, `xhs-card-${record.title || 'note'}.png`);
          return true;
      } catch (e) {
          console.error(e);
          return false;
      }
  };

  const handleBatchDownloadQRs = async () => {
      const ids: string[] = Array.from(selectedIds) as string[];
      if (ids.length === 0) return;

      const selectedItems = mergedItems.filter(i => ids.includes(String(i.id)));
      if (selectedItems.length === 0) { showToast("未选中任何笔记", "error"); return; }

      setIsDownloading(true);
      showToast(`正在生成 ${selectedItems.length} 张卡片...`, "info");

      let successCount = 0;
      for (let i = 0; i < selectedItems.length; i++) {
          const item = selectedItems[i];
          let recordToUse: PublishedRecord | null = null;
          const cleanItemTitle = cleanMarkdown(item.title);

          try {
              if (item._type === 'draft') {
                   const validImages = (item.images && item.images.length > 0) ? item.images : [DEFAULT_NOTE_IMAGE];
                   const parsedItem = parseNoteContent(item.content || '');
                   const qrcode = await publishToXHS({
                       title: cleanItemTitle || parsedItem.title,
                       content: parsedItem.body,
                       imageUrls: validImages
                   });
                   const newRecord: PublishedRecord = {
                       id: `pub-${Date.now()}-${Math.random().toString(36).substr(2,5)}`,
                       title: cleanItemTitle, content: item.content, coverImage: validImages[0], imageUrls: validImages,
                       qrCodeUrl: qrcode, publishedAt: Date.now(), folder: item.folder
                   };
                   if (onSavePublished) onSavePublished(newRecord);
                   if (onDeleteDraft) onDeleteDraft(String(item.id));
                   recordToUse = newRecord;
              } else {
                  let pubRecord = { ...item } as any;
                  if (!pubRecord.qrCodeUrl) {
                      const validImages = (pubRecord.imageUrls && pubRecord.imageUrls.length > 0) ? pubRecord.imageUrls : (pubRecord.coverImage ? [pubRecord.coverImage] : [DEFAULT_NOTE_IMAGE]);
                      const parsedItem = parseNoteContent(pubRecord.content || '');
                      const qrcode = await publishToXHS({
                          title: cleanItemTitle || parsedItem.title,
                          content: parsedItem.body,
                          imageUrls: validImages
                      });
                      pubRecord.qrCodeUrl = qrcode;
                      pubRecord.imageUrls = validImages;
                      if (onSavePublished) {
                          const { _type, timestamp, ...cleanRecord } = pubRecord;
                          onSavePublished(cleanRecord as PublishedRecord);
                      }
                  }
                  recordToUse = pubRecord as PublishedRecord;
              }
              if (recordToUse) {
                  const success = await handleDownloadCard(recordToUse);
                  if (success) successCount++;
              }
          } catch (e: any) { console.error(`Failed: ${item.title}`, e); }
          await new Promise(r => setTimeout(r, 1000));
      }
      setIsDownloading(false);
      setIsSelectionMode(false);
      setSelectedIds(new Set());
      showToast(`已生成 ${successCount} 张卡片，笔记已同步`);
  };

  const handlePublish = async () => {
      if (!displayTitle.trim()) return showToast("请填写标题", 'error');
      setIsPublishing(true);
      setPublishingStep('正在上传发布信息...');
      try {
          const rawImages = images.length > 0 ? images : [DEFAULT_NOTE_IMAGE];
          const newId = activeItemId?.startsWith('draft') ? `pub-${Date.now()}` : (activeItemId || `pub-${Date.now()}`);

          // 检查是否已经有发布记录（可能已经有二维码）
          const existingRecord = publishedHistory.find(p => p.id === activeItemId);
          let qrcode = existingRecord?.qrCodeUrl || '';

          // 只有在没有二维码时才调用 API
          if (!qrcode) {
              qrcode = await publishToXHS({ title: displayTitle, content: displayFullBody, imageUrls: rawImages });
          } else {
              console.log('使用已有二维码，跳过 API 调用');
          }

          const finalRecord: PublishedRecord = {
              id: newId,
              title: displayTitle,
              content: safeContent,
              coverImage: rawImages[0],
              imageUrls: rawImages,
              qrCodeUrl: qrcode,
              publishedAt: existingRecord?.publishedAt || Date.now(),
              folder: activeFolder !== '全部' ? activeFolder : undefined
          };

          if (onSavePublished) onSavePublished(finalRecord);

          const isDraft = drafts.some(d => String(d.id) === String(activeItemId));
          if (activeItemId && isDraft && onDeleteDraft) onDeleteDraft(activeItemId);

          setShowQrModal(finalRecord);
          setActiveTab('all');
          showToast(qrcode === existingRecord?.qrCodeUrl ? "已使用现有二维码" : "发布成功");
      } catch (e: any) {
          showToast(`发布失败: ${e.message}`, 'error');
      } finally {
          setIsPublishing(false);
          setPublishingStep('');
      }
  };

  const safeImages = images.length > 0 ? images : [DEFAULT_NOTE_IMAGE];
  const handleNewNoteWrapper = () => { if (onNewNote) { onNewNote(); setActiveTab('preview'); } };
  const titleCount = getCharacterCount(displayTitle);
  const bodyCount = getCharacterCount(displayFullBody);

  return (
    <div className="w-full h-full flex flex-col bg-white relative overflow-hidden lg:rounded-[3rem] lg:border-[8px] lg:border-slate-900 lg:shadow-2xl lg:max-w-[375px] lg:max-h-[812px] font-sans selection:bg-rose-100 selection:text-rose-900">
        {toast.show && <Toast message={toast.message} type={toast.type} onClose={() => setToast({...toast, show: false})} />}
        
        {/* Status Bar */}
        <div className="h-11 flex justify-between items-end px-6 pb-2 shrink-0 bg-white z-50">
            <div className="text-[15px] font-semibold text-black tracking-tight">09:41</div>
            <div className="flex gap-1.5 text-black items-center"><Signal size={16} strokeWidth={2.5}/><Wifi size={16} strokeWidth={2.5}/><Battery size={20} strokeWidth={2.5}/></div>
        </div>

        <div className="flex-1 overflow-y-auto no-scrollbar bg-white relative">
            {activeTab === 'preview' ? (
                <div className="flex flex-col animate-fade-in min-h-full pb-[60px] relative">
                    {/* Header */}
                    <div className="h-11 flex items-center justify-between px-3 sticky top-0 z-40 bg-white/95 backdrop-blur-md border-b border-slate-50/50">
                        <ChevronLeft size={28} className="text-[#333] cursor-pointer hover:text-slate-600 transition-colors" strokeWidth={1.5} onClick={() => setActiveTab('all')} />
                        <div className="flex items-center gap-2 mr-auto ml-2">
                             <img src={user?.avatar || "https://api.dicebear.com/7.x/notionists/svg?seed=creator"} className="w-8 h-8 rounded-full object-cover border border-slate-100"/>
                             <div className="flex flex-col justify-center">
                                 <span className="text-[12px] font-bold text-[#333] truncate max-w-[80px] leading-tight">{user?.username || "创作者"}</span>
                                 <span className="text-[9px] text-slate-400 leading-tight">发布于 上海</span>
                             </div>
                             <button className="bg-rose-50 text-[#ff2442] text-[10px] font-bold px-2.5 py-1 rounded-full ml-1">关注</button>
                        </div>
                        <div className="flex gap-2 text-[#333] items-center">
                            <button onClick={handleNewNoteWrapper} className="p-1.5 hover:bg-slate-100 rounded-full transition-colors text-slate-600" title="新建笔记"><FilePlus size={20} strokeWidth={1.5}/></button>
                            <button onClick={() => onSaveToLibrary(displayTitle, safeContent, 'note', activeItemId || undefined, activeFolder !== '全部' ? activeFolder : undefined)} className="p-1.5 hover:bg-slate-100 rounded-full transition-colors text-slate-600"><Save size={20} strokeWidth={1.5}/></button>
                            <button className="p-1.5 hover:bg-slate-100 rounded-full transition-colors text-slate-600"><Share2 size={20} strokeWidth={1.5} /></button>
                        </div>
                    </div>

                    {/* Image Carousel (小红书风格：完全填充，居中裁剪) */}
                    <div className="w-full relative aspect-[4/5] bg-black group">
                        {(isImageUploading || isPublishing) && (
                            <div className="absolute inset-0 bg-black/60 backdrop-blur-sm z-20 flex flex-col items-center justify-center text-white animate-fade-in">
                                <Loader2 size={32} className="animate-spin mb-2"/>
                                <span className="text-xs font-bold">{isPublishing ? (publishingStep || '处理中...') : '上传处理中...'}</span>
                            </div>
                        )}
                        <div ref={imageScrollRef} className="w-full h-full flex overflow-x-auto snap-x snap-mandatory no-scrollbar" onScroll={handleImageScroll}>
                            {safeImages.map((img, idx) => (
                                <div key={idx} className="w-full h-full shrink-0 snap-center relative">
                                    <img src={img} className="w-full h-full object-cover" />
                                    {images.length > 0 && (
                                        <button onClick={(e) => { e.stopPropagation(); handleDeleteImage(idx); }} className="absolute top-3 right-3 p-2 bg-black/40 text-white rounded-full backdrop-blur-md opacity-0 group-hover:opacity-100 transition-all active:scale-90 hover:bg-red-500/80 z-20"><Trash2 size={16}/></button>
                                    )}
                                </div>
                            ))}
                        </div>
                        <div onClick={() => fileInputRef.current?.click()} className="absolute bottom-4 left-4 flex items-center justify-center transition-opacity cursor-pointer z-10 hover:scale-105 active:scale-95">
                            <div className="bg-black/40 backdrop-blur px-3 py-1.5 rounded-full flex items-center gap-1.5 shadow-lg text-white/90 border border-white/10">
                                {isImageUploading ? <Loader2 size={14} className="animate-spin"/> : <Camera size={14}/>}
                                <span className="text-[10px] font-bold">配图 ({images.length})</span>
                            </div>
                        </div>
                        <input type="file" multiple accept="image/*" className="hidden" ref={fileInputRef} onChange={handleUploadWrapper} />
                        {safeImages.length > 1 && (
                            <div className="absolute bottom-3 left-1/2 -translate-x-1/2 flex gap-1.5 z-10">
                                {safeImages.map((_, i) => (
                                    <button 
                                        key={i} 
                                        onClick={() => scrollToImage(i)}
                                        className={`w-1.5 h-1.5 rounded-full transition-all ${i === currentImageIndex ? 'bg-[#ff2442] scale-125' : 'bg-white/50 hover:bg-white'}`}
                                    />
                                ))}
                            </div>
                        )}
                        <div className="absolute top-3 right-3 bg-black/30 backdrop-blur px-2 py-0.5 rounded-full text-[10px] text-white font-medium opacity-80">{currentImageIndex + 1}/{safeImages.length}</div>
                    </div>

                    {/* Content Body */}
                    <div className="px-4 py-4 space-y-2 min-h-[400px]">
                        <div className="relative mb-2">
                            <textarea
                                ref={titleTextareaRef}
                                value={displayTitle}
                                onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); bodyTextareaRef.current?.focus(); } }}
                                onChange={(e) => { const newTitle = e.target.value.replace(/\n/g, ' '); onContentChange(`${newTitle}\n${displayFullBody}`); }}
                                className="w-full text-[16px] font-bold text-[#333] border-none outline-none bg-transparent placeholder:text-slate-300 leading-normal pr-12 resize-none overflow-hidden block"
                                placeholder="填写标题会有更多赞哦~"
                                rows={1}
                            />
                            <div className={`absolute right-0 top-1.5 text-[10px] font-mono px-1.5 py-0.5 rounded ${titleCount > 20 ? 'text-red-500 bg-red-50 font-bold' : 'text-slate-300'}`}>{titleCount}/20</div>
                        </div>
                        <div className="relative">
                            <textarea 
                                ref={bodyTextareaRef}
                                value={displayFullBody} 
                                onChange={(e) => onContentChange(`${displayTitle}\n${e.target.value}`)} 
                                className="w-full text-[14px] leading-relaxed text-[#333] border-none outline-none resize-none bg-transparent placeholder:text-slate-300 min-h-[400px]" 
                                placeholder="添加正文" 
                            />
                            <div className={`text-right text-[10px] font-mono mt-1`}>
                                <span className={`px-1.5 py-0.5 rounded ${bodyCount > 1000 ? 'text-red-500 bg-red-50 font-bold' : 'text-black font-bold'}`}>{bodyCount}/1000</span>
                            </div>
                        </div>
                        <div className="flex flex-wrap gap-2 mt-4 pt-4 border-t border-slate-50">
                            <button className="flex items-center gap-1 px-3 py-1.5 bg-slate-50 rounded-full text-[12px] text-slate-600 font-medium active:scale-95 transition-transform"><Plus size={12}/> 话题</button>
                            <button className="flex items-center gap-1 px-3 py-1.5 bg-slate-50 rounded-full text-[12px] text-slate-600 font-medium active:scale-95 transition-transform"><MapPin size={12}/> {user?.location || '添加地点'}</button>
                            <button className="flex items-center gap-1 px-3 py-1.5 bg-slate-50 rounded-full text-[12px] text-slate-600 font-medium active:scale-95 transition-transform"><Lock size={12}/> 公开可见</button>
                        </div>
                        <div className="text-[10px] text-slate-300 mt-2 text-center">{new Date().toLocaleDateString()}</div>
                    </div>
                </div>
            ) : (
                <div className="flex flex-col min-h-full">
                    <div className="bg-white px-5 pt-4 pb-2 sticky top-0 z-40 border-b border-slate-50 shadow-sm">
                        <div className="flex items-center gap-3 mb-3">
                            <div className="flex-1 relative">
                                <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400"/>
                                <input value={searchQuery} onChange={e => setSearchQuery(e.target.value)} placeholder="搜索笔记..." className="w-full bg-slate-100 text-xs rounded-full pl-9 pr-4 py-2 outline-none focus:ring-2 focus:ring-slate-200 transition-all placeholder:text-slate-400 text-slate-700"/>
                            </div>
                            <button onClick={() => { setIsSelectionMode(!isSelectionMode); setSelectedIds(new Set()); }} className={`p-2 rounded-full transition-colors ${isSelectionMode ? 'bg-[#ff2442] text-white' : 'bg-slate-100 text-slate-600'}`}>
                                {isSelectionMode ? <Check size={16}/> : <CheckSquare size={16}/>}
                            </button>
                        </div>
                        <div className="flex gap-2 overflow-x-auto no-scrollbar pb-2">
                             {folders.map(f => (
                                 <button key={f} onClick={() => setActiveFolder(f)} className={`shrink-0 px-3 py-1.5 rounded-full text-[11px] font-bold transition-all border whitespace-nowrap ${activeFolder === f ? 'bg-[#333] border-[#333] text-white' : 'bg-slate-50 border-slate-100 text-slate-500 hover:bg-slate-100'}`}>{f}</button>
                             ))}
                        </div>
                    </div>
                    <div className="p-2 columns-2 gap-2 space-y-2 pb-24">
                        {displayItems.length === 0 && <div className="col-span-2 pt-20 text-center text-slate-400 flex flex-col items-center"><FolderPlus size={32} className="mb-2 opacity-50"/><span className="text-xs">暂无笔记</span></div>}
                        {displayItems.map((item: any) => {
                            const isSelected = selectedIds.has(String(item.id));
                            const cover = item.coverImage || (item.images?.[0] || DEFAULT_NOTE_IMAGE);
                            const parsedItem = parseNoteContent(item.content || '');
                            const cleanItemTitle = cleanMarkdown(item.title || parsedItem.title || '');
                            const itemTitleCount = getCharacterCount(cleanItemTitle);
                            const itemBodyCount = getCharacterCount(parsedItem.body);

                            return (
                                <div key={String(item.id)} className={`bg-white rounded-xl overflow-hidden shadow-sm break-inside-avoid relative border border-slate-100 transition-all ${isSelectionMode ? 'ring-2 ring-transparent' : 'active:scale-[0.98]'}`} onClick={() => handleItemClick(item)}>
                                    <div className="relative group bg-slate-50 min-h-[120px]">
                                        {/* 小红书风格：封面图完全填充，居中裁剪 */}
                                        <img src={cover} className="w-full h-full object-cover block" />
                                        {item._type === 'published' ? <div className="absolute top-2 left-2 px-1.5 py-0.5 rounded text-[8px] font-bold text-white backdrop-blur-md shadow-sm bg-[#ff2442]/90">已发布</div> : <div className="absolute top-2 left-2 px-1.5 py-0.5 rounded text-[8px] font-bold text-slate-600 backdrop-blur-md shadow-sm bg-white/90 border border-slate-100">草稿</div>}
                                        {item._type === 'published' && !isSelectionMode && (
                                            <div className="absolute bottom-0 right-0 p-1.5 bg-black/30 backdrop-blur-sm rounded-tl-xl cursor-pointer hover:bg-rose-500/80 transition-colors z-20" onClick={(e) => { e.stopPropagation(); if (item.qrCodeUrl) setShowQrModal(item); }}>
                                                {item.qrCodeUrl ? <QrCode size={12} className="text-white"/> : <Loader2 size={12} className="animate-spin text-white"/>}
                                            </div>
                                        )}
                                        {isSelectionMode && (
                                            <div className={`absolute inset-0 bg-white/10 z-30 flex justify-end p-2`}>
                                                <div className={`w-5 h-5 rounded-full border-[1.5px] flex items-center justify-center transition-all shadow-sm ${isSelected ? 'bg-[#ff2442] border-[#ff2442]' : 'bg-black/20 border-white backdrop-blur-sm'}`}>
                                                    {isSelected && <Check size={12} className="text-white" strokeWidth={3} />}
                                                </div>
                                            </div>
                                        )}
                                    </div>
                                    <div className="p-2.5">
                                        <div className="text-[13px] font-bold text-[#333] line-clamp-2 leading-tight mb-1 min-h-[18px]">{cleanItemTitle || '未命名'}</div>
                                        <div className="flex items-center gap-2 mb-2">
                                            <span className="text-[9px] text-slate-400 font-mono bg-slate-50 px-1 rounded">标题: {itemTitleCount}</span>
                                            <span className="text-[9px] text-slate-400 font-mono bg-slate-50 px-1 rounded">正文: {itemBodyCount}</span>
                                        </div>
                                        <div className="flex items-center justify-between border-t border-slate-50 pt-2">
                                            <div className="flex items-center gap-1">
                                                <div className="w-4 h-4 rounded-full bg-slate-200 overflow-hidden shrink-0"><img src={user?.avatar} className="w-full h-full object-cover"/></div>
                                                <span className="text-[10px] text-slate-400 scale-90 origin-left truncate max-w-[60px]">{user?.username}</span>
                                            </div>
                                            <div className="flex items-center gap-0.5 text-slate-400"><Heart size={10} /><span className="text-[10px]">0</span></div>
                                        </div>
                                    </div>
                                </div>
                            );
                        })}
                    </div>
                </div>
            )}
        </div>

        {activeTab === 'preview' && (
            <div className="absolute bottom-0 left-0 right-0 h-[52px] bg-white border-t border-slate-100 flex items-center px-4 justify-between z-50">
                <div className="flex-1 bg-slate-100 h-9 rounded-full px-4 flex items-center text-slate-400 text-xs mr-4"><span className="truncate">说点什么...</span></div>
                <div className="flex items-center gap-5 text-[#333]">
                    <div className="flex flex-col items-center gap-0.5"><Heart size={20} strokeWidth={1.5} /><span className="text-[10px] font-medium">0</span></div>
                    <div className="flex flex-col items-center gap-0.5"><Star size={20} strokeWidth={1.5} /><span className="text-[10px] font-medium">0</span></div>
                    <div className="flex flex-col items-center gap-0.5"><MessageCircle size={20} strokeWidth={1.5} /><span className="text-[10px] font-medium">0</span></div>
                </div>
            </div>
        )}

        {activeTab === 'preview' && !activePublishedRecord && (
            <div className="absolute bottom-[65px] right-4 flex flex-col gap-3 z-50 items-end animate-fade-in">
                <button onClick={handlePublish} disabled={isPublishing} className="h-9 px-4 bg-[#ff2442] text-white rounded-full shadow-lg flex items-center justify-center gap-1.5 active:scale-90 transition-transform disabled:opacity-50 font-bold text-xs shadow-rose-200/50">
                    {isPublishing ? <Loader2 size={14} className="animate-spin"/> : <Send size={14}/>} 发布笔记
                </button>
            </div>
        )}

        {isSelectionMode && activeTab !== 'preview' && (
            <div className="absolute bottom-0 left-0 right-0 p-3 bg-white border-t border-slate-100 z-50 animate-fade-in pb-6 shadow-[0_-4px_20px_rgba(0,0,0,0.05)]">
                <div className="flex gap-2">
                    <button onClick={() => setShowArchiveModal(true)} disabled={selectedIds.size === 0} className="flex-1 h-10 bg-slate-900 text-white rounded-lg text-xs font-bold flex items-center justify-center gap-1.5 active:scale-95 disabled:bg-slate-300 disabled:text-white"><FolderPlus size={14}/> 归档</button>
                    <button onClick={handleBatchDownloadQRs} disabled={selectedIds.size === 0 || isDownloading} className="flex-1 h-10 bg-slate-100 text-slate-900 rounded-lg text-xs font-bold flex items-center justify-center gap-1.5 active:scale-95 disabled:text-slate-400">
                        {isDownloading ? <Loader2 size={14} className="animate-spin"/> : <QrCode size={14}/>} 批量二维码
                    </button>
                    <button onClick={handleBatchDelete} disabled={selectedIds.size === 0} className="w-12 h-10 bg-red-50 text-red-500 rounded-lg flex items-center justify-center active:scale-95 disabled:bg-slate-50 disabled:text-slate-300"><Trash2 size={16}/></button>
                </div>
            </div>
        )}

        {activeTab !== 'preview' && !isSelectionMode && (
            <div className="absolute bottom-0 left-0 right-0 h-[60px] bg-white border-t border-slate-50 px-6 flex items-center justify-between z-40 pb-4">
                <div className="flex flex-col items-center gap-0.5 text-[#333] font-bold cursor-pointer"><span className="text-[14px]">首页</span><div className="w-4 h-0.5 bg-red-500 rounded-full"/></div>
                <div className="flex flex-col items-center gap-0.5 text-slate-400 font-medium cursor-pointer"><span className="text-[14px]">视频</span></div>
                <div onClick={handleNewNoteWrapper} className="w-12 h-9 bg-[#ff2442] rounded-[10px] flex items-center justify-center text-white shadow-lg shadow-red-50 active:scale-90 transition-transform cursor-pointer"><Plus size={22} strokeWidth={3}/></div>
                <div className="flex flex-col items-center gap-0.5 text-slate-400 font-medium cursor-pointer"><span className="text-[14px]">消息</span></div>
                <div className="flex flex-col items-center gap-0.5 text-slate-400 font-medium cursor-pointer"><span className="text-[14px]">我</span></div>
            </div>
        )}

        {showArchiveModal && (
            <div className="fixed inset-0 z-[110] flex items-center justify-center p-6 bg-black/60 backdrop-blur-sm">
                <div className="bg-white rounded-[24px] w-full max-w-xs p-6 shadow-2xl animate-fade-in relative">
                    <h3 className="text-base font-bold text-slate-900 mb-4 text-center">移动到分类</h3>
                    <div className="flex flex-wrap gap-2 mb-4 justify-center">{folders.filter(f => f !== '全部').map(f => (<button key={f} onClick={() => setNewFolderName(f)} className="px-3 py-1 bg-slate-100 rounded-full text-xs text-slate-600 hover:bg-slate-200">{f}</button>))}</div>
                    <input value={newFolderName} onChange={e => setNewFolderName(e.target.value)} placeholder="输入或新建分类名称..." className="w-full px-4 py-3 bg-slate-50 border border-slate-100 rounded-xl outline-none text-sm font-bold focus:ring-2 focus:ring-[#ff2442]/10 mb-4 text-center" autoFocus />
                    <div className="flex gap-2"><button onClick={() => setShowArchiveModal(false)} className="flex-1 h-10 bg-slate-100 text-slate-500 rounded-lg font-bold text-xs">取消</button><button onClick={handleBatchArchive} className="flex-1 h-10 bg-[#ff2442] text-white rounded-lg font-bold text-xs shadow-lg shadow-rose-200">确认移动</button></div>
                </div>
            </div>
        )}

        {showQrModal && (
            <div className="fixed inset-0 z-[100] flex items-center justify-center p-6 bg-slate-900/60 backdrop-blur-xl animate-fade-in" onClick={() => setShowQrModal(null)}>
                <div className="relative w-full max-w-[400px] flex flex-col gap-6" onClick={e => e.stopPropagation()}>
                    <div className="bg-white rounded-[24px] overflow-hidden shadow-2xl shadow-black/20 ring-1 ring-white/20">
                        <div className="relative w-full bg-slate-100 flex items-center justify-center" style={{ aspectRatio: '3/4' }}>
                             <img
                                src={showQrModal.coverImage || showQrModal.imageUrls?.[0]}
                                className="w-full h-full object-contain block"
                                alt="分享卡片预览"
                             />

                             {/* 渐变遮罩 */}
                             <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-transparent to-transparent opacity-80 pointer-events-none"></div>

                             {/* 底部信息 */}
                             <div className="absolute bottom-0 left-0 right-0 p-6 flex flex-col justify-end pointer-events-none">
                                <div className="text-white">
                                    <h3 className="text-[18px] font-bold leading-snug line-clamp-2 mb-2 drop-shadow-md">{cleanMarkdown(showQrModal.title || '笔记分享')}</h3>
                                    <div className="flex items-center gap-2 opacity-90">
                                        <div className="w-5 h-5 rounded-full bg-white/20 backdrop-blur-sm flex items-center justify-center">
                                            <div className="w-2.5 h-2.5 bg-[#ff2442] rounded-full shadow-sm"></div>
                                        </div>
                                        <span className="text-xs font-medium tracking-wide">已同步至小红书云端</span>
                                    </div>
                                </div>
                             </div>

                             {/* 二维码悬浮窗 (右上角) */}
                             <div className="absolute top-4 right-4 w-20 h-20 bg-white rounded-xl p-1.5 shadow-xl border border-white/50 z-20">
                                 {showQrModal.qrCodeUrl ? (
                                     <img src={showQrModal.qrCodeUrl} className="w-full h-full object-contain mix-blend-multiply opacity-95 block"/>
                                 ) : (
                                     <div className="w-full h-full flex items-center justify-center bg-slate-50 rounded"><Loader2 size={20} className="animate-spin text-slate-300"/></div>
                                 )}
                             </div>
                        </div>
                    </div>

                    <div className="flex flex-col gap-3">
                        <button
                            onClick={() => handleDownloadCard(showQrModal).then(s => s && showToast('已保存到相册'))}
                            className="w-full py-3.5 bg-white text-slate-900 rounded-full font-bold text-sm shadow-xl active:scale-95 transition-all flex items-center justify-center gap-2 hover:bg-slate-50"
                        >
                            <DownloadCloud size={18} className="text-slate-900"/> 保存分享卡片 (3:4)
                        </button>
                        <button
                            onClick={() => setShowQrModal(null)}
                            className="w-full py-3.5 bg-black/40 text-white hover:text-white rounded-full font-bold text-sm border border-white/20 hover:bg-white/10 active:scale-95 transition-all backdrop-blur-md"
                        >
                            关闭
                        </button>
                    </div>
                </div>
            </div>
        )}
    </div>
  );
};

export default MobilePreview;
