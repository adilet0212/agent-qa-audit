// Boots the freight-order-intake API with the REAL model from the service's .env
// (LLM_PROVIDER=google, LLM_MODEL, GOOGLE_GENERATIVE_AI_API_KEY), wrapped in a counter:
//   - every model call attempt (including the service's own retries) is counted and logged
//     to CALL_LOG as one JSON line: number, time, duration, ok or the error message;
//   - once MAX_MODEL_CALLS attempts have been made (counted across restarts, from the log),
//     further attempts fail at once without touching the network. The same happens after the
//     first 429 (rate limit) from the provider. The service then stores
//     the email as extraction_failed, as it would for any provider failure.
// The service's pipeline, prompt, retries (3 attempts) and timeout (30 s) are unchanged.
//
// Usage (service built with `npm run build`):
//   unset ANTHROPIC_BASE_URL; SERVICE_DIR=../freight-order-intake \
//   DATABASE_URL=postgres://postgres:postgres@localhost:5432/intake_audit \
//   MAX_MODEL_CALLS=90 CALL_LOG=../_logs/live/model_calls.jsonl PORT=3000 node tools/live_model_server.mjs
//
// The API key is read by the provider package from the environment. This script never prints it.

import { appendFileSync, existsSync, mkdirSync, readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

if (process.env.ANTHROPIC_BASE_URL) {
  console.error('ANTHROPIC_BASE_URL is set. Unset it before starting a server.');
  process.exit(1);
}
const databaseUrl = process.env.DATABASE_URL ?? '';
if (!databaseUrl.endsWith('/intake_audit')) {
  console.error('Set DATABASE_URL explicitly to the intake_audit database.');
  process.exit(1);
}

const serviceDir = resolve(process.env.SERVICE_DIR ?? '../freight-order-intake');
const fromService = (path) => import(pathToFileURL(resolve(serviceDir, path)).href);

// Provider settings and the key come from the service's .env. Variables already set in the
// environment win (that is how DATABASE_URL above stays explicit).
process.loadEnvFile(resolve(serviceDir, '.env'));
if (process.env.LLM_PROVIDER !== 'google' || !process.env.LLM_MODEL) {
  console.error('The service .env must set LLM_PROVIDER=google and LLM_MODEL.');
  process.exit(1);
}
const modelId = process.env.LLM_MODEL;
const key = process.env.GOOGLE_GENERATIVE_AI_API_KEY ?? '';

const maxCalls = Number(process.env.MAX_MODEL_CALLS ?? 90);
const callLog = resolve(process.env.CALL_LOG ?? '../_logs/live/model_calls.jsonl');
mkdirSync(dirname(callLog), { recursive: true });
// Calls already made tonight, from earlier runs of this script.
let calls = existsSync(callLog)
  ? readFileSync(callLog, 'utf8').split('\n').filter(Boolean).length
  : 0;

// Never let the key reach a log line, even inside a provider's error message.
// Set after the first 429 from the provider: every later call fails at once, unsent.
let rateLimited = false;

const scrub = (text) => (key ? String(text).replaceAll(key, '[redacted]') : String(text));

const { Test } = await fromService('node_modules/@nestjs/testing/index.js');
const { overrideModels } = await fromService('node_modules/@nestjs/ai/dist/testing/index.js');
const { wrapLanguageModel } = await fromService('node_modules/ai/dist/index.js');
const { google } = await fromService('node_modules/@ai-sdk/google/dist/index.js');
const { AppModule } = await fromService('dist/app.module.js');
const { configureApp } = await fromService('dist/configure-app.js');

const counted = wrapLanguageModel({
  model: google(modelId),
  middleware: {
    // generateObject (what the service uses) goes through doGenerate.
    wrapGenerate: async ({ doGenerate }) => {
      if (calls >= maxCalls) {
        throw new Error(`Audit call cap reached (${maxCalls}); no request sent`);
      }
      if (rateLimited) {
        throw new Error('Provider rate limit (429) seen earlier; no request sent');
      }
      calls += 1;
      const n = calls;
      const startedAt = Date.now();
      try {
        const result = await doGenerate();
        appendFileSync(callLog, JSON.stringify({ n, at: new Date(startedAt).toISOString(), ms: Date.now() - startedAt, ok: true, model: modelId }) + '\n');
        return result;
      } catch (error) {
        appendFileSync(callLog, JSON.stringify({ n, at: new Date(startedAt).toISOString(), ms: Date.now() - startedAt, ok: false, model: modelId, status: error?.statusCode ?? null, error: scrub(error?.message ?? error).slice(0, 300) }) + '\n');
        // Over the provider's limit: stop calling for the rest of this run, retries included.
        if (error?.statusCode === 429) rateLimited = true;
        throw error;
      }
    },
    // Not used by the service; refuse rather than call uncounted.
    wrapStream: async () => {
      throw new Error('Streaming is not counted by this audit launcher');
    },
  },
});

const moduleRef = await overrideModels(
  Test.createTestingModule({ imports: [AppModule] }),
  { default: counted },
).compile();
const app = moduleRef.createNestApplication();
configureApp(app);
const port = Number(process.env.PORT ?? 3000);
await app.listen(port);
console.log(`live API on http://localhost:${port} (google/${modelId}), calls so far ${calls}/${maxCalls}`);

for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, async () => {
    console.log(`model call attempts so far: ${calls}/${maxCalls}`);
    await app.close();
    process.exit(0);
  });
}
