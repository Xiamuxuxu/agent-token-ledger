function fmtNum(n) {
  n = Number(n || 0);
  if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M';
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'K';
  return String(Math.round(n));
}

async function init() {
  const toggle = document.getElementById('toggleEnabled');
  const dot = document.getElementById('statusDot');
  const statusText = document.getElementById('statusText');

  const today = new Date().toISOString().slice(0, 10);
  const st = await chrome.storage.local.get(['enabled', 'todayDate', 'todayTurns', 'todayTokens']);
  toggle.checked = st.enabled !== false;

  const isSameDay = st.todayDate === today;
  document.getElementById('todayTurns').textContent = String(isSameDay ? (st.todayTurns || 0) : 0);
  document.getElementById('todayTokens').textContent = fmtNum(isSameDay ? (st.todayTokens || 0) : 0);

  toggle.onchange = () => chrome.storage.local.set({ enabled: toggle.checked });
  document.getElementById('openBtn').onclick = () => chrome.tabs.create({ url: 'http://127.0.0.1:8765' });

  chrome.runtime.sendMessage({ type: 'CHECK_HEALTH' }, (res) => {
    if (res && res.ok) {
      dot.classList.add('on');
      statusText.textContent = '本地已连接';
    } else {
      dot.classList.remove('on');
      statusText.textContent = '看板未启动';
    }
  });
}

init();
