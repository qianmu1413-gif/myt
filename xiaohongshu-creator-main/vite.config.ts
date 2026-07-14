import path from 'path';
import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';
import { proxySpiderXhs, readJsonBody } from './api/xhsProxyCore.js';
import { handleXhsAuth } from './api/xhsAuthCore.js';
import { handleCosAuth, handleCosConfig, handleCosDelete, handleCosUpload, readBinaryBody } from './api/cosCore.js';

const spiderXhsProxyPlugin = () => ({
    name: 'spider-xhs-proxy',
    configureServer(server: any) {
        server.middlewares.use(async (req: any, res: any, next: any) => {
            if (
                !req.url ||
                (
                    !req.url.startsWith('/api/xhs-proxy') &&
                    !req.url.startsWith('/api/xhs-auth') &&
                    !req.url.startsWith('/api/cos-auth') &&
                    !req.url.startsWith('/api/cos-config') &&
                    !req.url.startsWith('/api/cos-delete') &&
                    !req.url.startsWith('/api/cos-upload')
                )
            ) {
                return next();
            }

            res.setHeader('Access-Control-Allow-Origin', '*');
            res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
            res.setHeader('Access-Control-Allow-Headers', 'Content-Type');

            if (req.method === 'OPTIONS') {
                res.statusCode = 200;
                res.end();
                return;
            }

            if (req.url.startsWith('/api/cos-config') && req.method === 'GET') {
                try {
                    const { status, body } = await handleCosConfig();
                    res.statusCode = status;
                    res.setHeader('Content-Type', 'application/json; charset=utf-8');
                    res.end(JSON.stringify(body));
                } catch (error: any) {
                    res.statusCode = 500;
                    res.setHeader('Content-Type', 'application/json; charset=utf-8');
                    res.end(JSON.stringify({
                        success: false,
                        message: error?.message || 'COS 配置接口异常'
                    }));
                }
                return;
            }

            if (req.url.startsWith('/api/cos-upload') && req.method === 'POST') {
                try {
                    const rawBody = await readBinaryBody(req);
                    const { status, body } = await handleCosUpload({
                        fileName: req.headers['x-file-name'],
                        contentType: req.headers['content-type'],
                        headers: req.headers
                    }, rawBody);
                    res.statusCode = status;
                    res.setHeader('Content-Type', 'application/json; charset=utf-8');
                    res.end(JSON.stringify(body));
                } catch (error: any) {
                    res.statusCode = 500;
                    res.setHeader('Content-Type', 'application/json; charset=utf-8');
                    res.end(JSON.stringify({
                        success: false,
                        message: error?.message || 'COS 上传接口异常'
                    }));
                }
                return;
            }

            if (req.method !== 'POST') {
                res.statusCode = 405;
                res.setHeader('Content-Type', 'application/json; charset=utf-8');
                res.end(JSON.stringify({
                    success: false,
                    message: 'Method not allowed'
                }));
                return;
            }

            try {
                const payload = await readJsonBody(req);
                const { status, body } = req.url.startsWith('/api/xhs-auth')
                    ? await handleXhsAuth(payload)
                    : req.url.startsWith('/api/xhs-proxy')
                        ? await proxySpiderXhs(payload, fetch)
                        : req.url.startsWith('/api/cos-auth')
                            ? await handleCosAuth(payload)
                            : await handleCosDelete(payload);
                res.statusCode = status;
                res.setHeader('Content-Type', 'application/json; charset=utf-8');
                res.end(JSON.stringify(body));
            } catch (error: any) {
                res.statusCode = 500;
                res.setHeader('Content-Type', 'application/json; charset=utf-8');
                res.end(JSON.stringify({
                    success: false,
                    message: error?.message || 'Spider_XHS 代理异常'
                }));
            }
        });
    }
});

export default defineConfig(({ mode }) => {
    const env = loadEnv(mode, '.', '');
    Object.assign(process.env, env);
    return {
      server: {
        port: 3000,
        host: '0.0.0.0',
        proxy: {
          '/api/publish-proxy': {
            target: 'https://www.myaibot.vip',
            changeOrigin: true,
            rewrite: (path) => {
              // 将 /api/publish-proxy 请求转发到目标 API
              return '/api/rednote/publish';
            },
            configure: (proxy, options) => {
              proxy.on('proxyReq', (proxyReq, req, res) => {
                // 从请求体中提取数据并重新构造请求
                if (req.method === 'POST') {
                  let body = '';
                  req.on('data', chunk => {
                    body += chunk.toString();
                  });
                  req.on('end', () => {
                    try {
                      const data = JSON.parse(body);
                      const newBody = JSON.stringify(data);
                      proxyReq.setHeader('Content-Length', Buffer.byteLength(newBody));
                      proxyReq.write(newBody);
                      proxyReq.end();
                    } catch (e) {
                      proxyReq.end();
                    }
                  });
                }
              });
            }
          }
        }
      },
      plugins: [react(), spiderXhsProxyPlugin()],
      define: {
        'process.env.API_KEY': JSON.stringify(env.GEMINI_API_KEY),
        'process.env.GEMINI_API_KEY': JSON.stringify(env.GEMINI_API_KEY)
      },
      build: {
        rollupOptions: {
          output: {
            manualChunks: {
              react: ['react', 'react-dom'],
              supabase: ['@supabase/supabase-js'],
              mammoth: ['mammoth'],
              cos: ['cos-js-sdk-v5']
            }
          }
        }
      },
      resolve: {
        alias: {
          '@': path.resolve(__dirname, '.'),
        }
      }
    };
});
