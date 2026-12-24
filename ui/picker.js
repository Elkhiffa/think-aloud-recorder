// 选择窗口：列出当前打开的窗口或显示器的实时画面，点一张即选中并关闭。
(() => {
  const $ = id => document.getElementById(id);
  const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  // A game title may carry a running clock, so the saved choice is also recognised by window class and program.
  const family = value => String(value).split(':').slice(-2).join(':');
  let kind = 'window';

  function render(data) {
    kind = data.kind;
    const name = kind === 'window' ? '游戏窗口' : '显示器';
    $('heading').textContent = '选择' + name; document.title = '选择' + name;
    const items = data.items || [];
    const exact = items.some(item => item.itemValue === data.current);
    const sameFamily = kind === 'window' ? items.filter(item => family(item.itemValue) === family(data.current)) : [];
    const chosen = item => exact ? item.itemValue === data.current : sameFamily.length === 1 && sameFamily[0] === item;
    $('status').textContent = items.length ? '' : '没有找到可选的' + name + '。';
    $('cards').innerHTML = items.map(item => {
      const [, program = '', title = item.itemName] = kind === 'window' ? /^\[(.*?)\]: (.*)$/s.exec(item.itemName) || [] : [];
      const shot = item.picture ? `<img src="${escapeHTML(item.picture)}" alt="">` : '<span>已最小化</span>';
      return `<button class="card" type="button" role="option" aria-selected="${chosen(item)}" data-value="${escapeHTML(item.itemValue)}"><span class="shot">${shot}</span><b>${escapeHTML(title)}</b>${program ? `<small>${escapeHTML(program)}</small>` : ''}</button>`;
    }).join('');
    $('cards').querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest' });
  }

  async function load() {
    $('status').textContent = '正在读取画面…';
    try {
      const response = await window.pywebview.api.load();
      if (!response?.ok) throw new Error(response?.error || '读取失败，请重试。');
      render(response.data);
    } catch (error) { $('status').textContent = error.message; }
  }

  $('cards').onclick = async event => {
    const card = event.target.closest('.card'); if (!card) return;
    const response = await window.pywebview.api.pick(card.dataset.value);
    if (!response?.ok) $('status').textContent = response?.error || '没能选中，请重试。';
  };
  $('reload').onclick = load;
  let started = false;
  const begin = () => { if (!started) { started = true; load(); } };
  window.addEventListener('pywebviewready', begin); if (window.pywebview?.api) begin();
})();
