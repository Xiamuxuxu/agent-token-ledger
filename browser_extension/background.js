const LEDGER_BASE = 'http://127.0.0.1:8765';

async function checkHealth() {
  try {
    const res = await fetch(`${LEDGER_BASE}/api/health`, { method: 'GET' });
    if (!res.ok) return { ok: false };
    const data = await res.json();
    return { ok: Boolean(data && data.ok) };
  } catch (_) {
    return { ok: false };
  }
}

async function ingestEvent(payload) {
  const { enabled = true } = await chrome.storage.local.get(['enabled']);
  if (!enabled) return { ok: false, skipped: true };

  try {
    const res = await fetch(`${LEDGER_BASE}/api/ingest`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) return { ok: false };
    const data = await res.json();
    const today = new Date().toISOString().slice(0, 10);
    const st = await chrome.storage.local.get(['todayDate', 'todayTurns', 'todayTokens']);
    const isSameDay = st.todayDate === today;
    const turns = (isSameDay ? (st.todayTurns || 0) : 0) + (data.inserted ? 1 : 0);
    const toks = (isSameDay ? (st.todayTokens || 0) : 0) + (payload.input_tokens || 0) + (payload.output_tokens || 0);
    await chrome.storage.local.set({
      todayDate: today,
      todayTurns: turns,
      todayTokens: toks,
      lastAgent: payload.agent,
      lastSync: new Date().toLocaleTimeString(),
    });
    return { ok: true, ...data };
  } catch (_) {
    return { ok: false };
  }
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || !msg.type) return false;
  if (msg.type === 'INGEST_EVENT') {
    ingestEvent(msg.payload).then(sendResponse);
    return true;
  }
  if (msg.type === 'CHECK_HEALTH') {
    checkHealth().then(sendResponse);
    return true;
  }
  return false;
});
