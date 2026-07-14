import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const projectRoot = path.resolve(__dirname, "..");
const envPath = path.join(projectRoot, ".env.local");

const loadDotEnv = (targetPath) => {
  if (!fs.existsSync(targetPath)) return;

  const raw = fs.readFileSync(targetPath, "utf8");
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;

    const eqIndex = trimmed.indexOf("=");
    if (eqIndex === -1) continue;

    const key = trimmed.slice(0, eqIndex).trim();
    let value = trimmed.slice(eqIndex + 1).trim();

    if (
      (value.startsWith('"') && value.endsWith('"')) ||
      (value.startsWith("'") && value.endsWith("'"))
    ) {
      value = value.slice(1, -1);
    }

    if (!(key in process.env)) {
      process.env[key] = value;
    }
  }
};

const normalizeBaseUrl = (input) => {
  let baseUrl = String(input || "").trim().replace(/\/+$/, "");
  if (!baseUrl) {
    throw new Error("缺少 Gemini Base URL，请检查 .env.local");
  }

  // Antigravity's Gemini-native gateway mounts under /antigravity and expects
  // v1beta model endpoints instead of OpenAI-compatible /chat/completions.
  if (baseUrl.includes("/antigravity")) {
    return baseUrl;
  }

  if (!baseUrl.endsWith("/v1") && !baseUrl.endsWith("/v1beta")) {
    baseUrl = `${baseUrl}/v1`;
  }
  return baseUrl;
};

const isAntigravityNativeBase = (baseUrl) => baseUrl.includes("/antigravity");

const extractNativeGeminiText = (parsed) => {
  const candidates = parsed?.candidates;
  if (!Array.isArray(candidates)) return "";

  const parts = candidates.flatMap((candidate) =>
    candidate?.content?.parts && Array.isArray(candidate.content.parts)
      ? candidate.content.parts
      : []
  );

  return parts
    .map((part) => (typeof part?.text === "string" ? part.text : ""))
    .join("\n")
    .trim();
};

const callOpenAICompatible = async (baseUrl, apiKey, model) => {
  return fetch(`${baseUrl}/chat/completions`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${apiKey}`,
    },
    body: JSON.stringify({
      model,
      messages: [
        {
          role: "user",
          content: "Reply with only OK.",
        },
      ],
      temperature: 0.1,
      max_tokens: 32,
    }),
  });
};

const callAntigravityNativeGemini = async (baseUrl, apiKey, model) => {
  return fetch(`${baseUrl}/v1beta/models/${model}:generateContent`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${apiKey}`,
    },
    body: JSON.stringify({
      contents: [
        {
          parts: [
            {
              text: "Reply with only OK.",
            },
          ],
        },
      ],
    }),
  });
};

const maskSecret = (value) => {
  if (!value) return "(empty)";
  if (value.length <= 10) return `${value.slice(0, 3)}***`;
  return `${value.slice(0, 6)}...${value.slice(-4)}`;
};

const isGatewayWarning = (text) =>
  typeof text === "string" &&
  text.includes("This version of Antigravity is no longer supported");

loadDotEnv(envPath);

const apiKey =
  process.env.GEMINI_API_KEY ||
  process.env.VITE_GEMINI_API_KEY ||
  "";
const baseUrl = normalizeBaseUrl(
  process.env.GOOGLE_GEMINI_BASE_URL ||
  process.env.GEMINI_BASE_URL ||
  process.env.VITE_GEMINI_BASE_URL
);
const defaultModel =
  process.env.GEMINI_MODEL ||
  process.env.VITE_GEMINI_MODEL ||
  "gemini-3.1-pro";

if (!apiKey) {
  throw new Error("缺少 Gemini API Key，请检查 .env.local");
}

const argModels = process.argv.slice(2).map((item) => item.trim()).filter(Boolean);
const candidateModels = [...new Set(
  (argModels.length ? argModels : [
    defaultModel,
    "gemini-3.1-pro-high",
    "gemini-2.5-flash",
  ]).filter(Boolean)
)];

console.log("Gemini gateway test");
console.log(`- env file: ${path.relative(projectRoot, envPath)}`);
console.log(`- base URL: ${baseUrl}`);
console.log(`- protocol: ${isAntigravityNativeBase(baseUrl) ? "gemini-native" : "openai-compatible"}`);
console.log(`- API key: ${maskSecret(apiKey)}`);
console.log(`- models: ${candidateModels.join(", ")}`);
console.log("");

let successCount = 0;

for (const model of candidateModels) {
  const response = isAntigravityNativeBase(baseUrl)
    ? await callAntigravityNativeGemini(baseUrl, apiKey, model)
    : await callOpenAICompatible(baseUrl, apiKey, model);

  let bodyText = "";
  try {
    bodyText = await response.text();
  } catch (error) {
    bodyText = String(error?.message || error);
  }

  let parsed;
  try {
    parsed = JSON.parse(bodyText);
  } catch {
    parsed = null;
  }

  const content = isAntigravityNativeBase(baseUrl)
    ? extractNativeGeminiText(parsed)
    : parsed?.choices?.[0]?.message?.content || "";
  const errorMessage = parsed?.error?.message || bodyText || `HTTP ${response.status}`;

  if (response.ok && content && !isGatewayWarning(content)) {
    successCount += 1;
    console.log(`[OK] ${model}`);
    console.log(`     ${String(content).trim().slice(0, 120)}`);
  } else {
    console.log(`[FAIL] ${model}`);
    console.log(`       ${(isGatewayWarning(content) ? content : errorMessage).slice(0, 180)}`);
  }

  console.log("");
}

if (!successCount) {
  process.exitCode = 1;
}
