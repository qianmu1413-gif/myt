#!/usr/bin/env node

const https = require('https');
const http = require('http');
const url = require('url');

const targetUrl = process.argv[2];
if (!targetUrl) {
  console.error('Usage: node fetch_url.js <url>');
  process.exit(1);
}

const parsedUrl = url.parse(targetUrl);
const proxyHost = '127.0.0.1';
const proxyPort = 7897;

// 使用 HTTP CONNECT 方法通过代理
const options = {
  host: proxyHost,
  port: proxyPort,
  method: 'CONNECT',
  path: `${parsedUrl.hostname}:443`
};

const proxyReq = http.request(options);

proxyReq.on('connect', (res, socket) => {
  // 创建 HTTPS 请求，禁用证书验证
  const agent = new https.Agent({
    socket: socket,
    rejectUnauthorized: false,
    secureOptions: require('constants').SSL_OP_LEGACY_SERVER_CONNECT
  });

  const requestOptions = {
    hostname: parsedUrl.hostname,
    path: parsedUrl.path,
    method: 'GET',
    agent: agent,
    headers: {
      'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36'
    }
  };

  const req = https.request(requestOptions, (response) => {
    let data = '';
    response.setEncoding('utf8');
    response.on('data', (chunk) => {
      data += chunk;
    });
    response.on('end', () => {
      console.log(data);
    });
  });

  req.on('error', (e) => {
    console.error('Request error:', e.message);
    process.exit(1);
  });

  req.end();
});

proxyReq.on('error', (e) => {
  console.error('Proxy connection error:', e.message);
  process.exit(1);
});

proxyReq.end();
