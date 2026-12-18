// Boots the freight-order-intake API on a real port, with the real database, but with
// @nestjs/ai's FakeModel instead of a real provider. No API key, no network, no cost.
//
// It is the same trick the service's own API tests use (overrideModels from
// @nestjs/ai/testing), only listening on a port so black-box tests can reach it.
//
// Usage (from anywhere; the service must be built first with `npm run build`):
//   SERVICE_DIR=../freight-order-intake \
//   DATABASE_URL=postgres://postgres:postgres@localhost:5432/intake_audit \
//   FAKE_MODE=order PORT=3000 node tools/fake_model_server.mjs
//
// FAKE_MODE:
//   order       (default) every model call answers with the same clean extraction
//   not_order   every model call answers "this email is not an order request"
//   outage      every model call fails like a provider 503 (retried, then gives up)
//
// One server can also act differently per email: a tag anywhere in the subject or body
// overrides FAKE_MODE for that email's model call. Tests use this.
//   [fake-model: outage]   [fake-model: not_order]   [fake-model: order]
//
// The fake model ignores the email text: whatever is sent, the answer is canned.
// That makes it good for wiring checks (status codes, dedupe, storage, outage handling),
// useless for judging extraction quality.

import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

// Where the service lives. Imports go through its node_modules and its dist/ build,
// so this script needs no npm install of its own.
const serviceDir = resolve(process.env.SERVICE_DIR ?? '../freight-order-intake');
const fromService = (path) => import(pathToFileURL(resolve(serviceDir, path)).href);

// AppModule still builds the real model from these before it is replaced; a model id
// alone does not need a key, and the replaced model is never called.
process.env.LLM_PROVIDER ??= 'anthropic';
process.env.LLM_MODEL ??= 'replaced-by-fake-model';
if (!process.env.DATABASE_URL) {
  console.error('Set DATABASE_URL explicitly (never rely on the service .env here).');
  process.exit(1);
}

const { Test } = await fromService('node_modules/@nestjs/testing/index.js');
const { FakeModel, overrideModels, providerError } = await fromService(
  'node_modules/@nestjs/ai/dist/testing/index.js',
);
const { AppModule } = await fromService('dist/app.module.js');
const { configureApp } = await fromService('dist/configure-app.js');

// A complete, unambiguous order. Same content as the service's test fixture
// (test/fixtures/extracted-order.ts), so the gate should auto-accept it.
const cleanOrder = {
  isOrderRequest: true,
  customerName: 'Maple Ridge Foods',
  referenceNumber: 'PO-48213',
  equipmentType: 'dry_van',
  stops: [
    {
      type: 'pickup',
      companyName: 'Maple Ridge Foods',
      street: '120 Industrial Rd',
      city: 'Brampton',
      region: 'on',
      postalCode: 'l6t 4x3',
      windowStart: '2026-11-17T08:00',
      windowEnd: '2026-11-17T12:00',
    },
    {
      type: 'delivery',
      companyName: 'Lakeshore Grocers DC',
      street: '4500 W 47th St',
      city: 'Chicago',
      region: 'IL',
      postalCode: '60632',
      windowStart: '2026-11-18T09:00',
      windowEnd: null,
    },
  ],
  commodities: [
    {
      description: 'Canned goods',
      quantity: 18,
      commodityType: 'skid',
      weightValue: 21600,
      weightUnit: 'lbs',
    },
  ],
  rateAmount: 1850,
  rateCurrency: 'USD',
  specialInstructions: null,
  ambiguities: [],
};

const mode = process.env.FAKE_MODE ?? 'order';
const answers = {
  order: () => ({ object: cleanOrder, usage: { inputTokens: 412, outputTokens: 187 } }),
  not_order: () => ({ object: { ...cleanOrder, isOrderRequest: false } }),
  outage: () => providerError(503, { message: 'fake outage' }),
};
if (!answers[mode]) {
  console.error(`Unknown FAKE_MODE "${mode}". Use one of: ${Object.keys(answers).join(', ')}`);
  process.exit(1);
}

// A function instead of a list: the fake answers every call, however many there are.
// The prompt the service builds contains the subject and body, so a tag in either is seen here.
const TAG = /\[fake-model: (order|not_order|outage)\]/;
const model = new FakeModel((call) => {
  const tagged = TAG.exec(call.lastUserMessage ?? '')?.[1];
  return answers[tagged ?? mode]();
});

const moduleRef = await overrideModels(
  Test.createTestingModule({ imports: [AppModule] }),
  { default: model },
).compile();
const app = moduleRef.createNestApplication();
configureApp(app); // the same pipes and CORS as src/main.ts
const port = Number(process.env.PORT ?? 3000);
await app.listen(port);
console.log(`fake-model API on http://localhost:${port} (FAKE_MODE=${mode})`);

// On Ctrl-C (or a stop signal), say how many model calls the run caused, then shut down.
// Useful for questions like "did a repeated email cost a second model call?".
for (const signal of ['SIGINT', 'SIGTERM']) {
  process.on(signal, async () => {
    console.log(`model calls this run: ${model.calls.length}`);
    await app.close();
    process.exit(0);
  });
}
