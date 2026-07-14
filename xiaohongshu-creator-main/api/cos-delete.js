import { handleCosDelete } from './cosCore.js';

export default async function handler(req, res) {
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type');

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
    const payload =
      req.body && typeof req.body === 'object'
        ? req.body
        : (() => {
            try {
              return JSON.parse(req.body || '{}');
            } catch (error) {
              return {};
            }
          })();

    const { status, body } = await handleCosDelete(payload);
    return res.status(status).json(body);
  } catch (error) {
    return res.status(500).json({
      success: false,
      message: error instanceof Error ? error.message : String(error)
    });
  }
}
