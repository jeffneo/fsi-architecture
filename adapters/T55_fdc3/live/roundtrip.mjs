// T55 live check: send the happy DACP capture through the official @finos/fdc3 package. Every message is parsed and
// validated by the package's BrowserTypes.Convert (throws on a schema violation) and re-serialized; every context is
// validated by the package's context Convert. Prints {version, capture, detail} as JSON. No network.
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { BrowserTypes, Convert as Ctx } from '@finos/fdc3';

const require = createRequire(import.meta.url);
const version = JSON.parse(readFileSync(require.resolve('@finos/fdc3/package.json'), 'utf8')).version;
const C = BrowserTypes.Convert;
const MSG = {
  raiseIntentRequest: [C.toRaiseIntentRequest, C.raiseIntentRequestToJson],
  broadcastRequest: [C.toBroadcastRequest, C.broadcastRequestToJson],
};
const CTX = {
  'fdc3.instrument': [Ctx.toInstrument, Ctx.instrumentToJson],
  'fdc3.portfolio': [Ctx.toPortfolio, Ctx.portfolioToJson],
};
const capture = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const detail = { messagesValidated: 0, contextsValidated: {}, spoofedUserRejected: false };
for (const s of capture.sessions) {
  s.messages = s.messages.map((m) => {
    const [parse, toJson] = MSG[m.type];
    const out = JSON.parse(toJson(parse(JSON.stringify(m))));
    const ctx = out.payload.context;
    const [cparse, ctoJson] = CTX[ctx.type];
    out.payload.context = JSON.parse(ctoJson(cparse(JSON.stringify(ctx))));
    detail.messagesValidated += 1;
    detail.contextsValidated[ctx.type] = (detail.contextsValidated[ctx.type] || 0) + 1;
    return out;
  });
}
// Negative probe: a user identity smuggled into a message's meta is refused by the package's own types.
const probe = structuredClone(capture.sessions[0].messages[0]);
probe.meta.user = 'T55-U-ANALYST2';
try { C.toRaiseIntentRequest(JSON.stringify(probe)); } catch { detail.spoofedUserRejected = true; }
process.stdout.write(JSON.stringify({ version, capture, detail }));
