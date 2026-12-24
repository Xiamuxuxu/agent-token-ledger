(() => {
  const host = location.hostname;
  function detectSite(h) {
    if (h.includes('gemini.google.com')) {
      return { agent: 'Gemini Web', provider: 'google', model: 'gemini-2.5-pro', sel: 'model-response, .model-response-text, message-content' };
    }
    if (h.includes('claude.ai')) {
      return { agent: 'Claude Web', provider: 'anthropic', model: 'claude-sonnet-4', sel: '[data-is-streaming], .font-claude-message, [data-testid="chat-message-content"]' };
    }
    if (h.includes('grok.com') || h.includes('x.com')) {
      return {
        agent: 'Grok Web',
        provider: 'xai',
        model: 'grok-3',
        onlyPath: h.includes('x.com') ? '/grok' : '',
        sel: '.message-bubble, [data-testid="message-text"], .response-content-markdown, .markdown-content, .prose, [class*="markdown"]',
      };
    }
    if (h.includes('deepseek.com')) {
      return { agent: 'DeepSeek Web', provider: 'deepseek', model: 'deepseek-r1', sel: '.ds-markdown, .ds-markdown-paragraph, [class*="assistant"] .markdown-body' };
    }
    if (h.includes('kimi.')) {
      return { agent: 'Kimi Web', provider: 'moonshot', model: 'kimi-k2', sel: '[class*="markdown"], .segment-content-box' };
    }
    if (h.includes('doubao.com')) {
      return { agent: '豆包 Web', provider: 'bytedance', model: 'doubao-pro', sel: '[data-testid="message_text_content"], .flow-markdown-body' };
    }
    if (h.includes('qwen.ai') || h.includes('tongyi.aliyun.com')) {
      return { agent: '千问 Web', provider: 'alibaba', model: 'qwen-max', sel: '.markdown-body, [class*="answer-content"]' };
    }
    if (h.includes('perplexity.ai')) {
      return { agent: 'Perplexity Web', provider: 'perplexity', model: 'sonar-pro', sel: '.prose, [class*="markdown"]' };
    }
    return { agent: 'ChatGPT Web', provider: 'openai', model: 'gpt-4o', sel: '[data-message-author-role="assistant"]' };
  }

  const SITE = detectSite(host);

  function estimateTokens(text) {
    if (!text) return 0;
    const clean = text.trim();
    if (!clean) return 0;
    const cjk = (clean.match(/[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]/g) || []).length;
    const other = Math.max(0, clean.length - cjk);
    return Math.max(1, Math.round(cjk * 0.72 + other / 3.8));
  }

  let pendingInputTokens = 0;
  let lastReportedCount = 0;
  let lastReportedLen = 0;
  let debounceTimer = null;

  function isActivePath() {
    return !SITE.onlyPath || location.pathname.toLowerCase().includes(SITE.onlyPath);
  }

  function capturePromptTokens() {
    if (!isActivePath()) return;
    const el = document.querySelector('textarea, [contenteditable="true"][role="textbox"], rich-textarea, [contenteditable="true"]');
    if (!el) return;
    const txt = (el.value !== undefined ? el.value : el.innerText) || '';
    const est = estimateTokens(txt);
    if (est > 0) pendingInputTokens = est;
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) capturePromptTokens();
  }, true);

  document.addEventListener('click', (e) => {
    const btn = e.target && e.target.closest && e.target.closest('button');
    if (btn) capturePromptTokens();
  }, true);

  function flushTurn() {
    if (!isActivePath()) return;
    const nodes = document.querySelectorAll(SITE.sel);
    if (!nodes.length) return;
    const lastNode = nodes[nodes.length - 1];
    const outText = (lastNode.innerText || '').trim();
    if (outText.length < 4) return;

    const count = nodes.length;
    if (count === lastReportedCount && Math.abs(outText.length - lastReportedLen) < 20) return;

    const outputTokens = estimateTokens(outText);
    const inputTokens = pendingInputTokens || Math.max(12, Math.round(outputTokens * 0.25));
    pendingInputTokens = 0;
    lastReportedCount = count;
    lastReportedLen = outText.length;

    const sessionId = location.pathname.replace(/^\/+/, '').slice(0, 80) || 'web-session';
    const eventId = `web_${SITE.provider}_${sessionId}_${count}_${outputTokens}`;

    try {
      chrome.runtime.sendMessage({
        type: 'INGEST_EVENT',
        payload: {
          event_id: eventId,
          agent: SITE.agent,
          provider: SITE.provider,
          model: SITE.model,
          input_tokens: inputTokens,
          output_tokens: outputTokens,
          session_id: sessionId,
          timestamp: new Date().toISOString(),
        },
      });
    } catch (_) {
      // Extension context may reload quietly
    }
  }

  const observer = new MutationObserver(() => {
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(flushTurn, 2600);
  });

  if (document.body) {
    observer.observe(document.body, { childList: true, subtree: true, characterData: true });
  }
})();
