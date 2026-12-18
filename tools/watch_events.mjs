// Prints every event the API's socket.io gateway sends (order.created, order.approved,
// order.reextracted), one line each. Uses socket.io-client from the service's node_modules.
//
// Usage: SERVICE_DIR=../freight-order-intake API=http://localhost:3000 node tools/watch_events.mjs

import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const serviceDir = resolve(process.env.SERVICE_DIR ?? '../freight-order-intake');
const clientPath = resolve(serviceDir, 'node_modules/socket.io-client/build/esm/index.js');
const { io } = await import(pathToFileURL(clientPath).href);

// The gateway only accepts the web app's origin (WEB_ORIGIN, default http://localhost:5173).
const socket = io(process.env.API ?? 'http://localhost:3000', {
  transports: ['websocket'],
  extraHeaders: { origin: process.env.ORIGIN ?? 'http://localhost:5173' },
});
socket.on('connect', () => console.log('connected'));
socket.onAny((event, order) => console.log(`${event} id=${order?.id} status=${order?.status}`));
