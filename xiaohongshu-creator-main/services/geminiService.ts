
import { FidelityMode, PersonaAnalysis, BulkNote, AttachedFile, SystemConfig } from "../types";
import { configRepo } from "./repository";
import { ANALYSIS_SYSTEM_PROMPT } from "../constants";
import mammoth from "mammoth/mammoth.browser";
import { apiMonitor } from "./apiMonitor";

// --- 文本清洗工具 ---
const cleanText = (text: string | undefined): string => {
    if (!text) return "";
    let cleaned = text;
    cleaned = cleaned.replace(/<thinking>[\s\S]*?<\/thinking>/gi, "");
    cleaned = cleaned.replace(/\[\[THOUGHT\]\][\s\S]*?\[\[\/THOUGHT\]\]/gi, "");
    cleaned = cleaned.replace(/^(Here is (the|a)|Sure, here is|Okay, here is|Based on the content).*?:/gmi, "");
    cleaned = cleaned.replace(/\*\*Persona\*\*:/gi, "**人设定位**:");
    cleaned = cleaned.replace(/\*\*Topic\*\*:/gi, "**主题分析**:");
    cleaned = cleaned.replace(/\*\*Target Audience\*\*:/gi, "**目标人群**:");
    cleaned = cleaned.replace(/\*\*Key Data\*\*:/gi, "**核心数据**:");
    return cleaned.trim();
};

const extractAndParseJSON = (text: string): PersonaAnalysis | null => {
    if (!text) return null;
    let json: PersonaAnalysis | null = null;
    try { json = JSON.parse(text); } catch (e) {}
    if (!json) {
        let cleanTextStr = text.replace(/```json/gi, '').replace(/```/g, '').trim();
        try { json = JSON.parse(cleanTextStr); } catch (e) {}
    }
    if (!json) {
        const match = text.match(/\{[\s\S]*\}/);
        if (match) { try { json = JSON.parse(match[0]); } catch (e) {} }
    }
    return json;
};

// --- 文件处理辅助 ---
const blobToArrayBuffer = (blob: Blob): Promise<ArrayBuffer> => {
    return new Promise((resolve, reject) => {
        if (!(blob instanceof Blob)) return reject(new Error("Input is not a Blob"));
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result as ArrayBuffer);
        reader.onerror = () => reject(new Error("FileReader failed"));
        reader.readAsArrayBuffer(blob);
    });
};

const blobToBase64 = (blob: Blob): Promise<string> => {
    return new Promise((resolve, reject) => {
        if (!blob || !(blob instanceof Blob)) return reject(new Error("Invalid Blob"));
        const reader = new FileReader();
        reader.onload = () => {
             const result = reader.result as string;
             resolve(result.includes(',') ? result.split(',')[1] : result);
        };
        reader.onerror = () => reject(new Error(`Read Failed: ${reader.error?.message}`));
        reader.readAsDataURL(blob);
    });
};

const fetchUrlAsBlob = async (url: string): Promise<Blob> => {
    const cleanUrl = url.split('?')[0];
    const timestampUrl = `${cleanUrl}?_t=${Date.now()}_${Math.random().toString(36).substring(7)}`; 
    try {
        const response = await fetch(timestampUrl, { cache: 'no-store', mode: 'cors', credentials: 'omit' }); 
        if (response.ok) return await response.blob();
    } catch (e) {}
    try {
        // Fallback to proxy
        const proxyUrl = `https://corsproxy.io/?${encodeURIComponent(url)}`;
        const res = await fetch(proxyUrl, { cache: 'no-store' });
        if (res.ok) return await res.blob();
    } catch (e) {}
    throw new Error("下载失败 (无法建立连接，请检查链接有效性或 CORS 配置)");
};

const extractDocxText = async (blob: Blob): Promise<string> => {
    try {
        const arrayBuffer = await blobToArrayBuffer(blob);
        if (mammoth) {
            const result = await mammoth.extractRawText({ arrayBuffer });
            return result.value;
        }
    } catch (e: any) {
        return `ERROR:DOCX_PARSE_FAILED (${e.message})`;
    }
    return "";
};

const ensurePdfWorker = async () => {
    // @ts-ignore
    if (typeof window !== 'undefined') {
        // @ts-ignore
        if (!window.pdfjsLib) {
            // Last resort: Try to reload script dynamically if missing
            console.warn("PDF Lib missing, attempting hot reload...");
            await new Promise((resolve) => {
                const script = document.createElement('script');
                script.src = 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js';
                script.onload = resolve;
                script.onerror = resolve;
                document.head.appendChild(script);
            });
        }
        
        // @ts-ignore
        if (window.pdfjsLib && !window.pdfjsLib.GlobalWorkerOptions.workerSrc) {
            // @ts-ignore
            window.pdfjsLib.GlobalWorkerOptions.workerSrc = 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js';
        }
    }
};

const extractPdfText = async (blob: Blob): Promise<string> => {
    await ensurePdfWorker();
    try {
        // @ts-ignore
        if (typeof window !== 'undefined' && window.pdfjsLib) {
            const arrayBuffer = await blobToArrayBuffer(blob);
            // @ts-ignore
            const loadingTask = window.pdfjsLib.getDocument({ data: arrayBuffer, cMapUrl: 'https://cdn.jsdelivr.net/npm/pdfjs-dist@3.11.174/cmaps/', cMapPacked: true });
            
            try {
                const pdf = await loadingTask.promise;
                let fullText = "";
                const maxPages = Math.min(pdf.numPages, 20); // Limit pages for performance
                for (let i = 1; i <= maxPages; i++) {
                    const page = await pdf.getPage(i);
                    const textContent = await page.getTextContent();
                    const pageText = textContent.items.map((item: any) => item.str).join(' ');
                    if (pageText.trim()) {
                        fullText += `[第${i}页]: ${pageText}\n`;
                    }
                }
                
                if (!fullText.trim()) {
                    return "ERROR:PDF_SCANNED_OR_EMPTY";
                }
                return fullText;

            } catch (pdfErr: any) {
                console.error("PDF Parsing Structure Error:", pdfErr);
                if (pdfErr.name === 'PasswordException') return "ERROR:PDF_PASSWORD_PROTECTED";
                return `ERROR:PDF_INTERNAL (${pdfErr.message})`;
            }
        }
        return "ERROR:PDF_LIB_MISSING";
    } catch (e: any) {
        console.error("PDF Blob Error:", e);
        return `ERROR:PDF_LOAD_FAILED (${e.message})`; 
    }
};

const prepareOpenAIPart = async (file: AttachedFile): Promise<{ type: string; text?: string; image_url?: { url: string } }> => {
    try {
        let mimeType = file.mimeType || 'text/plain';
        let base64Data = "";
        let blob: Blob | undefined = (file.file instanceof Blob) ? file.file : undefined;
        let usedRemote = false;

        if (file.name.endsWith('.pdf') && (!mimeType || mimeType === 'application/octet-stream')) {
            mimeType = 'application/pdf';
        }

        if (!blob) {
            if (file.data.startsWith('http')) {
                // 1. Remote URL -> Fetch Blob
                try { 
                    blob = await fetchUrlAsBlob(file.data); 
                    mimeType = blob.type || mimeType; 
                    usedRemote = true;
                } catch (fetchErr: any) { 
                    return { type: "text", text: `[系统错误: 无法下载文件 ${file.name} - ${fetchErr.message}。请让用户重新上传]` }; 
                }
            } else if (file.data.startsWith('data:')) {
                // 2. Data URI -> Convert back to Blob
                // This fixes the issue where loaded projects only have base64 string but no blob object
                try {
                    const res = await fetch(file.data);
                    blob = await res.blob();
                    
                    // Also extract pure base64 for image usage later
                    const parts = file.data.split(',');
                    if (parts.length === 2) base64Data = parts[1];
                } catch (e) {
                    return { type: "text", text: `[系统错误: 本地缓存数据损坏 ${file.name}，请重新上传]` };
                }
            }
        }

        if (!blob && !base64Data) return { type: "text", text: `[文件数据丢失: ${file.name}]` };

        // 1. PDF/DOCX (OpenAI Vision 不直接支持 PDF，转为纯文本)
        if (mimeType.includes('pdf') || file.name.endsWith('.pdf')) {
            if (blob) {
                let pdfText = await extractPdfText(blob);

                if (pdfText.startsWith('ERROR:') && !usedRemote && file.data.startsWith('http')) {
                    try {
                        const remoteBlob = await fetchUrlAsBlob(file.data);
                        const remoteText = await extractPdfText(remoteBlob);
                        if (!remoteText.startsWith('ERROR:')) {
                            pdfText = remoteText;
                        }
                    } catch (retryErr) { }
                }

                if (pdfText.startsWith('ERROR:')) {
                    const code = pdfText.split(':')[1];
                    let reason = pdfText;
                    if (code === 'PDF_SCANNED_OR_EMPTY') reason = "文件看起来是纯图片(扫描件)或无内容，无法直接提取文字";
                    if (code === 'PDF_PASSWORD_PROTECTED') reason = "文件被密码加密";
                    if (code === 'PDF_LIB_MISSING') reason = "PDF解析库未加载";
                    if (code === 'PDF_LOAD_FAILED') reason = "文件数据流读取失败，可能已损坏";
                    return { type: "text", text: `[PDF解析失败: ${file.name}]\n原因: ${reason}` };
                }

                if (pdfText.length > 50000) pdfText = pdfText.substring(0, 50000) + "\n...[PDF内容过长已截断]...";
                
                return { type: "text", text: `[PDF内容: ${file.name}]:\n${pdfText}` };
            }
            return { type: "text", text: `[PDF处理错误: ${file.name}]` };
        } 
        else if (file.name.endsWith('.docx') && blob) {
            let docxText = await extractDocxText(blob);
            if (docxText.startsWith('ERROR:')) return { type: "text", text: `[DOCX解析失败: ${file.name}]` };
            if (docxText.length > 50000) docxText = docxText.substring(0, 50000) + "\n...[DOCX内容过长已截断]...";
            return { type: "text", text: `[DOCX内容: ${file.name}]:\n${docxText}` };
        }
        // 2. Images (OpenAI Vision Format)
        else if (mimeType.startsWith('image/')) {
            let finalBase64 = base64Data;
            if (!finalBase64 && blob) finalBase64 = await blobToBase64(blob);
            if (!finalBase64 && file.data.startsWith('data:')) {
                 const parts = file.data.split(',');
                 if (parts.length === 2) finalBase64 = parts[1];
            }

            if (finalBase64) {
                 return {
                     type: "image_url",
                     image_url: {
                         url: `data:${mimeType};base64,${finalBase64}`
                     }
                 };
            }
        }
        else if (blob) {
            const isTextType = mimeType.startsWith('text/') || 
                               mimeType.includes('json') || 
                               mimeType.includes('javascript') || 
                               mimeType.includes('xml');
            
            const isTextExtension = file.name.match(/\.(txt|md|csv|json|js|ts|tsx|html|css|xml|log|ini|yaml|yml)$/i);

            if (isTextType || isTextExtension) {
                const text = await blob.text();
                if (text.length > 30000) {
                    return { type: "text", text: `[文件 ${file.name} 内容过长，已截取前 30000 字]:\n${text.substring(0, 30000)}...` };
                }
                return { type: "text", text: `[文本内容: ${file.name}]:\n${text}` };
            }

            return { type: "text", text: `[已忽略不支持的文件类型: ${file.name} (${mimeType})]` };
        }

        return { type: "text", text: `[未知类型: ${file.name}]` };

    } catch (e: any) { return { type: "text", text: `[系统错误: ${file.name} - ${e.message}]` }; }
};

const ANTIGRAVITY_UPGRADE_WARNING = "This version of Antigravity is no longer supported";

type ApiCallFailure = Error & {
    statusCode?: number;
    shouldFallback?: boolean;
};

const buildApiFailure = (message: string, statusCode?: number, shouldFallback: boolean = false): ApiCallFailure => {
    const error = new Error(message) as ApiCallFailure;
    error.statusCode = statusCode;
    error.shouldFallback = shouldFallback;
    return error;
};

const safeJsonParse = (text: string) => {
    try {
        return JSON.parse(text);
    } catch (e) {
        return null;
    }
};

const isGatewayUpgradeWarning = (text?: string) => {
    return typeof text === 'string' && text.includes(ANTIGRAVITY_UPGRADE_WARNING);
};

const isGeminiNativeBase = (baseUrl: string) => {
    const normalized = (baseUrl || '').toLowerCase();
    return normalized.includes('/antigravity') || normalized.includes('generativelanguage.googleapis.com');
};

const normalizeGeminiNativeBase = (baseUrl: string) => {
    return (baseUrl || '')
        .trim()
        .replace(/\/+$/, '')
        .replace(/\/v1beta(?:\/models)?$/i, '');
};

const normalizeOpenAIBase = (baseUrl: string) => {
    let normalized = (baseUrl || '').trim().replace(/\/+$/, '');
    if (!normalized.endsWith('/v1') && !normalized.endsWith('/v1beta')) {
        normalized = `${normalized}/v1`;
    }
    return normalized;
};

const extractGeminiText = (payload: any): string => {
    const candidates = Array.isArray(payload?.candidates) ? payload.candidates : [];
    const textParts = candidates.flatMap((candidate: any) => {
        const parts = Array.isArray(candidate?.content?.parts) ? candidate.content.parts : [];
        return parts
            .map((part: any) => typeof part?.text === 'string' ? part.text : '')
            .filter(Boolean);
    });
    return textParts.join('');
};

const extractGeminiUsage = (payload: any) => {
    const usage = payload?.usageMetadata;
    if (!usage) return undefined;
    return {
        input: usage.promptTokenCount || 0,
        output: usage.candidatesTokenCount || usage.responseTokenCount || 0,
        total: usage.totalTokenCount || 0
    };
};

const extractTextFromOpenAIContent = (content: any): string => {
    if (typeof content === 'string') return content;
    if (!Array.isArray(content)) return '';
    return content
        .map((part: any) => {
            if (typeof part === 'string') return part;
            if (part?.type === 'text') return part.text || '';
            return '';
        })
        .filter(Boolean)
        .join('\n');
};

const dataUrlToGeminiInlinePart = (url?: string) => {
    if (!url || !url.startsWith('data:')) return null;
    const match = url.match(/^data:([^;]+);base64,(.+)$/);
    if (!match) return null;
    return {
        inline_data: {
            mime_type: match[1],
            data: match[2]
        }
    };
};

const convertOpenAIContentToGeminiParts = (content: any) => {
    if (typeof content === 'string') {
        return content.trim() ? [{ text: content }] : [];
    }

    if (!Array.isArray(content)) return [];

    return content.flatMap((part: any) => {
        if (!part) return [];
        if (typeof part === 'string') {
            return part.trim() ? [{ text: part }] : [];
        }
        if (part.type === 'text' && part.text) {
            return [{ text: part.text }];
        }
        if (part.type === 'image_url') {
            const inlinePart = dataUrlToGeminiInlinePart(part.image_url?.url);
            if (inlinePart) return [inlinePart];
            return [{ text: '[提示: 当前图片地址不是 base64 data URL，Gemini 原生接口已忽略该图片。]' }];
        }
        return [];
    });
};

const buildGeminiRequestBody = (messages: any[], responseFormat: any, temperature: number) => {
    const systemMessages = messages
        .filter(message => message?.role === 'system')
        .map(message => extractTextFromOpenAIContent(message.content))
        .filter(Boolean);

    const contents = messages
        .filter(message => message?.role !== 'system')
        .map(message => {
            const parts = convertOpenAIContentToGeminiParts(message.content);
            if (!parts.length) return null;
            return {
                role: message.role === 'assistant' ? 'model' : 'user',
                parts
            };
        })
        .filter(Boolean);

    const generationConfig: any = {
        temperature,
        topP: 0.9,
        maxOutputTokens: 4000
    };

    if (responseFormat?.type === 'json_object') {
        generationConfig.responseMimeType = 'application/json';
    }

    const payload: any = {
        contents: contents.length ? contents : [{ role: 'user', parts: [{ text: 'ping' }] }],
        generationConfig
    };

    if (systemMessages.length) {
        payload.system_instruction = {
            parts: [{ text: systemMessages.join('\n\n') }]
        };
    }

    return payload;
};


// 获取可用的模型配置（按优先级排序）
const getAvailableModels = (config: SystemConfig) => {
    const models = config.models || [];
    return models
        .filter(m => m.enabled && m.apiKey)
        .sort((a, b) => a.priority - b.priority);
};

// 获取当前激活的模型配置 - 优化：简化逻辑
const getActiveModelConfig = (config: SystemConfig) => {
    const activeModelName = config.activeModel || 'gemini';

    // 优先使用 models 数组中的配置
    if (config.models?.length) {
        const model = config.models.find(m => m.name === activeModelName && m.enabled && m.apiKey);
        if (model) {
            return {
                apiKey: model.apiKey,
                baseUrl: model.baseUrl,
                model: model.model,
                name: model.name
            };
        }
    }

    // 降级到直接配置
    const directConfig = activeModelName === 'claude' ? config.claude : config.gemini;
    if (directConfig?.apiKey) {
        return {
            apiKey: directConfig.apiKey,
            baseUrl: directConfig.baseUrl,
            model: directConfig.model,
            name: activeModelName
        };
    }

    // 最后降级到 gemini
    return {
        apiKey: config.gemini.apiKey || '',
        baseUrl: config.gemini.baseUrl || 'https://api.vectorengine.ai/v1',
        model: config.gemini.model || 'gemini-3.1-pro-preview',
        name: 'gemini'
    };
};

const callOpenAI = async (
    config: SystemConfig,
    messages: any[],
    stream: boolean,
    onToken?: (text: string) => void,
    responseFormat?: any,
    temperature: number = 0.7,
    retryCount: number = 0
) => {
    const maxRetries = 3;

    try {
        // 获取当前模型配置
        const modelConfig = getActiveModelConfig(config);
        let apiKey = (modelConfig.apiKey || "").trim();
        let baseUrl = (modelConfig.baseUrl || "https://api.vectorengine.ai/v1").trim();
        const model = (modelConfig.model || "gemini-3.1-pro-preview").trim();
        const modelName = modelConfig.name;

        console.log(`[模型选择] 使用模型: ${modelName} (${model})`);

        if (!apiKey) {
            // 如果当前模型没有 API Key，尝试下一个可用模型
            const availableModels = getAvailableModels(config);
            if (availableModels.length > 0 && retryCount < availableModels.length) {
                console.log(`[自动降级] ${modelName} 未配置，切换到备用模型`);
                const fallbackModel = availableModels[retryCount];
                return await callOpenAI(
                    { ...config, activeModel: fallbackModel.name },
                    messages,
                    stream,
                    onToken,
                    responseFormat,
                    temperature,
                    retryCount + 1
                );
            }
            throw new Error(`${modelName} 模型未配置 API Key，请在系统配置中填写`);
        }

        // 强制纠错：如果 Key 是 sk- 开头，但 URL 包含了 googleapis.com，直接报错阻止
        if (apiKey.startsWith('sk-') && baseUrl.includes('googleapis.com')) {
            throw new Error("配置错误：您使用了第三方 Key (sk-...)，但 Base URL 却是 Google 官方地址。请在设置中将 Base URL 改为中转网关地址 (如 https://api.vectorengine.ai/v1)");
        }
        const useGeminiNative = isGeminiNativeBase(baseUrl);
        baseUrl = useGeminiNative ? normalizeGeminiNativeBase(baseUrl) : normalizeOpenAIBase(baseUrl);

        // Request Body
        const body: any = {
            model,
            messages,
            stream,
            temperature,
            max_tokens: 4000,
            top_p: 0.9,
            stream_options: stream ? { include_usage: true } : undefined
        };

        if (responseFormat) {
            body.response_format = responseFormat;
        }

        // Execute Fetch
        const controller = new AbortController();
        const timeoutId = setTimeout(() => controller.abort(), 120000);

        try {
            const endpoint = useGeminiNative
                ? `${baseUrl}/v1beta/models/${encodeURIComponent(model.replace(/^models\//, ''))}:${stream ? 'streamGenerateContent?alt=sse' : 'generateContent'}`
                : `${baseUrl}/chat/completions`;

            const requestBody = useGeminiNative
                ? buildGeminiRequestBody(messages, responseFormat, temperature)
                : body;

            const response = await fetch(endpoint, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${apiKey}`,
                    ...(useGeminiNative ? { 'x-goog-api-key': apiKey } : {})
                },
                body: JSON.stringify(requestBody),
                signal: controller.signal
            });

            clearTimeout(timeoutId);

            if (!response.ok) {
                const errText = await response.text();
                let errMsg = `请求失败 (${response.status})`;
                const errJson = safeJsonParse(errText);
                if (isGatewayUpgradeWarning(errText)) {
                    errMsg = errText.trim();
                } else if (errJson?.error?.message) {
                    errMsg = errJson.error.message;
                }

                apiMonitor.recordApiCall('gemini', false, errMsg);

                if ([401, 403, 500, 502, 503].includes(response.status) && retryCount < maxRetries) {
                    const availableModels = getAvailableModels(config);
                    const nextModelIndex = retryCount + 1;
                    if (nextModelIndex < availableModels.length) {
                        console.log(`[自动降级] ${modelName} 失败 (${response.status})，切换到备用模型`);
                        const fallbackModel = availableModels[nextModelIndex];
                        return await callOpenAI(
                            { ...config, activeModel: fallbackModel.name },
                            messages,
                            stream,
                            onToken,
                            responseFormat,
                            temperature,
                            nextModelIndex
                        );
                    }
                }

                throw buildApiFailure(errMsg, response.status, [401, 403, 500, 502, 503].includes(response.status));
            }

            // Handle Response
            let tokenUsage: { input: number; output: number; total: number } | undefined;

            if (stream && onToken) {
                if (useGeminiNative) {
                    const contentType = response.headers.get('content-type') || '';

                    if (!contentType.includes('text/event-stream')) {
                        const rawText = await response.text();
                        const parsed = safeJsonParse(rawText);
                        const content = extractGeminiText(parsed);

                        if (isGatewayUpgradeWarning(rawText) || isGatewayUpgradeWarning(content)) {
                            const warningText = rawText.trim() || content.trim();
                            apiMonitor.recordApiCall('gemini', false, warningText);
                            throw buildApiFailure(warningText, response.status, true);
                        }

                        if (parsed?.error?.message) {
                            apiMonitor.recordApiCall('gemini', false, parsed.error.message);
                            throw buildApiFailure(parsed.error.message, response.status, true);
                        }

                        tokenUsage = extractGeminiUsage(parsed);
                        if (content) {
                            onToken(content);
                            apiMonitor.recordApiCall('gemini', true, undefined, tokenUsage);
                            return content;
                        }

                        throw buildApiFailure("Gemini 原生接口返回了空响应", response.status, false);
                    }

                    const reader = response.body?.getReader();
                    const decoder = new TextDecoder("utf-8");
                    if (!reader) throw new Error("无法读取流响应");

                    let buffer = "";
                    let fullText = "";

                    while (true) {
                        const { done, value } = await reader.read();
                        if (done) break;

                        buffer += decoder.decode(value, { stream: true });
                        const lines = buffer.split('\n');
                        buffer = lines.pop() || "";

                        for (const line of lines) {
                            const trimmed = line.trim();
                            if (!trimmed || trimmed.startsWith('event:')) continue;
                            if (!trimmed.startsWith('data:')) continue;

                            const rawChunk = trimmed.slice(5).trim();
                            if (!rawChunk || rawChunk === '[DONE]') continue;

                            const chunk = safeJsonParse(rawChunk);
                            if (!chunk) continue;

                            const chunkText = extractGeminiText(chunk);
                            if (chunkText) {
                                fullText += chunkText;
                                onToken(fullText);
                            }

                            const chunkUsage = extractGeminiUsage(chunk);
                            if (chunkUsage) tokenUsage = chunkUsage;
                        }
                    }

                    const finalBuffer = buffer.trim();
                    if (finalBuffer && isGatewayUpgradeWarning(finalBuffer)) {
                        apiMonitor.recordApiCall('gemini', false, finalBuffer);
                        throw buildApiFailure(finalBuffer, response.status, true);
                    }

                    if (isGatewayUpgradeWarning(fullText)) {
                        apiMonitor.recordApiCall('gemini', false, fullText);
                        throw buildApiFailure(fullText, response.status, true);
                    }

                    apiMonitor.recordApiCall('gemini', true, undefined, tokenUsage);
                    return fullText;
                }

                const reader = response.body?.getReader();
                const decoder = new TextDecoder("utf-8");
                if (!reader) throw new Error("无法读取流响应");

                let buffer = "";
                let fullText = "";

                while (true) {
                    const { done, value } = await reader.read();
                    if (done) break;

                    buffer += decoder.decode(value, { stream: true });
                    const lines = buffer.split('\n');
                    buffer = lines.pop() || "";

                    for (const line of lines) {
                        const trimmed = line.trim();
                        if (!trimmed || trimmed === 'data: [DONE]') continue;
                        if (trimmed.startsWith('data: ')) {
                            try {
                                const json = JSON.parse(trimmed.slice(6));
                                const content = json.choices?.[0]?.delta?.content;
                                if (content) {
                                    fullText += content;
                                    onToken(fullText);
                                }
                                if (json.usage) {
                                    tokenUsage = {
                                        input: json.usage.prompt_tokens || 0,
                                        output: json.usage.completion_tokens || 0,
                                        total: json.usage.total_tokens || 0
                                    };
                                }
                            } catch (e) {
                                // 解析失败，跳过该行
                            }
                        }
                    }
                }

                apiMonitor.recordApiCall('gemini', true, undefined, tokenUsage);
                return fullText;
            } else {
                if (useGeminiNative) {
                    const rawText = await response.text();
                    const json = safeJsonParse(rawText);
                    const content = extractGeminiText(json);

                    if (isGatewayUpgradeWarning(rawText) || isGatewayUpgradeWarning(content)) {
                        const warningText = rawText.trim() || content.trim();
                        apiMonitor.recordApiCall('gemini', false, warningText);
                        throw buildApiFailure(warningText, response.status, true);
                    }

                    if (!content && json?.error) {
                        apiMonitor.recordApiCall('gemini', false, json.error.message);
                        throw buildApiFailure(json.error.message, response.status, true);
                    }

                    tokenUsage = extractGeminiUsage(json);
                    apiMonitor.recordApiCall('gemini', true, undefined, tokenUsage);
                    return content || "";
                }

                const json = await response.json();
                const content = json.choices?.[0]?.message?.content;
                if (!content && json.error) {
                    apiMonitor.recordApiCall('gemini', false, json.error.message);
                    throw new Error(json.error.message);
                }

                if (json.usage) {
                    tokenUsage = {
                        input: json.usage.prompt_tokens || 0,
                        output: json.usage.completion_tokens || 0,
                        total: json.usage.total_tokens || 0
                    };
                }

                apiMonitor.recordApiCall('gemini', true, undefined, tokenUsage);
                return content || "";
            }
        } catch (fetchError: any) {
            clearTimeout(timeoutId);
            if (fetchError.name === 'AbortError') {
                apiMonitor.recordApiCall('gemini', false, '请求超时');

                // 超时也尝试切换模型
                if (retryCount < maxRetries) {
                    const availableModels = getAvailableModels(config);
                    const nextModelIndex = retryCount + 1;
                    if (nextModelIndex < availableModels.length) {
                        console.log(`[自动降级] ${modelName} 超时，切换到备用模型`);
                        const fallbackModel = availableModels[nextModelIndex];
                        return await callOpenAI(
                            { ...config, activeModel: fallbackModel.name },
                            messages,
                            stream,
                            onToken,
                            responseFormat,
                            temperature,
                            nextModelIndex
                        );
                    }
                }

                throw new Error('请求超时');
            }

            if (fetchError?.shouldFallback && retryCount < maxRetries) {
                const availableModels = getAvailableModels(config);
                const nextModelIndex = retryCount + 1;
                if (nextModelIndex < availableModels.length) {
                    console.log(`[自动降级] ${modelName} 返回异常，切换到备用模型`);
                    const fallbackModel = availableModels[nextModelIndex];
                    return await callOpenAI(
                        { ...config, activeModel: fallbackModel.name },
                        messages,
                        stream,
                        onToken,
                        responseFormat,
                        temperature,
                        nextModelIndex
                    );
                }
            }

            throw fetchError;
        }
    } catch (error: any) {
        if (!error.message?.includes('记录失败')) {
            apiMonitor.recordApiCall('gemini', false, error.message);
        }
        throw error;
    }
};

// --- 业务函数 (保持接口签名不变) ---

export const analyzeMaterials = async (files: AttachedFile[]): Promise<string> => {
    if (files.length === 0) return "无文件";
    try {
        const config = await configRepo.getSystemConfig();
        const fileParts = await Promise.all(files.map(prepareOpenAIPart));

        const messages = [
            {
                role: "user",
                content: [
                    { type: "text", text: "请详细分析这些素材的卖点、核心信息以及适合的小红书营销角度。" },
                    ...fileParts
                ]
            }
        ];

        const text = await callOpenAI(config, messages, false, undefined, undefined, 0.4);
        return cleanText(text || "分析失败");
    } catch (e: any) { return `错误: ${e.message}`; }
};

const parseBulkNotes = (text: string): BulkNote[] => {
    const notes: BulkNote[] = [];
    const parts = text.split(/###\s*(?:方案|笔记|Version)\s*\d+/i);
    for (let i = 1; i < parts.length; i++) {
        const part = parts[i].trim();
        if (!part) continue;
        const titleMatch = part.match(/(?:标题|Title)[:：]\s*(.*?)(?:\n|$)/i);
        let title = ""; let content = "";
        if (titleMatch) {
            title = titleMatch[1].trim();
            content = part.replace(titleMatch[0], "").trim().replace(/^(?:正文|Content)[:：]\s*/i, "").trim();
        } else {
            // For bulk notes, we use a simple split but preserve body lines
            const lines = part.split('\n');
            title = lines[0].trim();
            content = lines.slice(1).join('\n').trim();
        }
        if (title || content) notes.push({ title, content });
    }
    return notes;
};

const parseSingleNote = (text: string): BulkNote | null => {
    if (!text) return null;
    const titleMatch = text.match(/(?:标题|Title)[:：]\s*(.*?)(?:\n|$)/i);
    if (titleMatch) {
        return {
            title: titleMatch[1].trim(),
            content: text.replace(titleMatch[0], "").trim().replace(/^(?:正文|Content)[:：]\s*/i, "").trim()
        };
    }

    const trimmed = text.trim();
    if (!trimmed) return null;
    
    const firstLineEnd = trimmed.indexOf('\n');
    if (firstLineEnd === -1) {
        return { title: trimmed, content: '' };
    }

    const title = trimmed.substring(0, firstLineEnd).trim();
    const content = trimmed.substring(firstLineEnd + 1).trim();
    
    return { title, content };
};

export const streamExpertGeneration = async (
    context: string, files: AttachedFile[], personaPrompt: string | undefined, fidelity: FidelityMode, count: number, wordLimit: number,
    onToken: (text: string, thought: string) => void
) => {
    const strictInstruction = fidelity === FidelityMode.STRICT
        ? `【严谨模式】严格基于素材创作，不编造任何具体信息（地点、价格、品牌等）。`
        : "【创意模式】可创意发挥。";

    const systemText = `专业小红书内容创作专家。中文输出。

${personaPrompt || ''}

${strictInstruction}

硬性要求：
1. 标题≤20字（严格限制，超过无效）
2. 正文字数：严格控制在${wordLimit}字左右（允许${Math.floor(wordLimit * 0.9)}-${Math.ceil(wordLimit * 1.1)}字范围，不要超出）
3. 内容要充实但不冗余，精准控制字数
4. 内容吸引人、有网感、有干货

${count > 1 ? `生成${count}个版本，格式：### 方案1\n### 方案2\n同一主题不同表达。每个方案都要严格控制在${wordLimit}字左右。` : ''}`;

    try {
        const config = await configRepo.getSystemConfig();
        const fileParts = await Promise.all(files.map(prepareOpenAIPart));

        const messages = [
            { role: "system", content: systemText },
            {
                role: "user",
                content: [
                    { type: "text", text: context },
                    ...fileParts
                ]
            }
        ];

        let accumulatedText = "";

        await callOpenAI(config, messages, true, (fullText) => {
            accumulatedText = fullText;
            onToken(cleanText(fullText), "");
        }, undefined, 0.5);

        const cleaned = cleanText(accumulatedText);
        let parsedNotes = count > 1 ? parseBulkNotes(cleaned) : [parseSingleNote(cleaned)].filter(n => n) as BulkNote[];
        return { dialogueText: cleaned, thought: "", notes: parsedNotes };

    } catch (e: any) {
        let errorMsg = e.message || "未知错误";
        if (errorMsg.includes('400') || errorMsg.includes('API key')) {
             errorMsg += "\n提示: 请检查 Base URL 是否正确";
        }
        return { dialogueText: `生成出错: ${errorMsg}`, thought: "", notes: [] };
    }
};

export const streamPersonaAnalysis = async (samples: string, onToken: (text: string) => void): Promise<PersonaAnalysis> => {
    try {
        const config = await configRepo.getSystemConfig();
        const messages = [
            { role: "system", content: ANALYSIS_SYSTEM_PROMPT },
            { role: "user", content: `Analyze persona: ${samples}` }
        ];

        const text = await callOpenAI(config, messages, false, undefined, { type: "json_object" }, 0.3);

        onToken(text);
        return extractAndParseJSON(text) || { tone: "默认" };
    } catch (e: any) {
        return { tone: "分析失败", keywords: [], emojiDensity: "", structure: "", writerPersonaPrompt: "" };
    }
};

export const testConnection = async (inputConfig?: SystemConfig) => {
    try {
        const config = inputConfig || await configRepo.getSystemConfig();

        // 获取当前激活的模型配置
        const modelConfig = getActiveModelConfig(config);
        console.log('[测试连接] 当前模型配置:', {
            name: modelConfig.name,
            hasApiKey: !!modelConfig.apiKey,
            baseUrl: modelConfig.baseUrl,
            model: modelConfig.model
        });

        const messages = [{ role: "user", content: "ping" }];

        const text = await callOpenAI(config, messages, false, undefined, undefined, 0.1);

        return { success: !!text, message: text ? `连接成功: ${text.substring(0, 30)}...` : "收到空响应" };

    } catch (e: any) {
        console.error('[测试连接失败]', e);
        let msg = e.message || "未知错误";
        if (msg.includes('404')) msg += "\n提示: 请检查 Base URL";
        if (msg.includes('400')) msg += "\n提示: 请检查模型名称";
        return { success: false, message: msg };
    }
};
