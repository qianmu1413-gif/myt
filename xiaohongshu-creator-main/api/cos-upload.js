import { handleCosUpload, readBinaryBody } from './cosCore.js';

export const config = {
  api: {
    bodyParser: false
  }
};

export default async function handler(req, res) {
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type, X-File-Name, X-Cos-Secret-Id, X-Cos-Secret-Key, X-Cos-Bucket, X-Cos-Region, X-Cos-Upload-Prefix, X-Cos-Public-Base-Url');

  if (req.method === 'OPTIONS') {
    return res.status(200).end();
  }

  if (req.method !== 'POST') {
    return res.status(405).json({
      success: false,
      message: 'Method not allowed'
    });
  }

  try {
    const body = await readBinaryBody(req);
    const { status, body: payload } = await handleCosUpload({
      fileName: req.headers['x-file-name'],
      contentType: req.headers['content-type'],
      headers: req.headers
    }, body);
    return res.status(status).json(payload);
  } catch (error) {
    return res.status(500).json({
      success: false,
      message: error instanceof Error ? error.message : String(error)
    });
  }
}
