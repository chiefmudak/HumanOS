(() => {
  const key = 'humanos-theme';
  const system = matchMedia('(prefers-color-scheme: dark)');
  let mode = 'system';
  try {
    const saved = localStorage.getItem(key);
    if (['light', 'dark'].includes(saved)) mode = saved;
  } catch {
    // The system theme remains usable with storage blocked.
  }

  function apply() {
    document.documentElement.dataset.theme = mode === 'system' ? (system.matches ? 'dark' : 'light') : mode;
  }

  apply();
  system.addEventListener('change', apply);
  document.addEventListener('DOMContentLoaded', () => {
    let choice = document.querySelector('[data-theme-choice]');
    if (!choice && document.body.classList.contains('legal')) {
      const label = document.createElement('label');
      label.className = 'theme-control';
      label.innerHTML = '<span class="sr-only">Тема оформления</span><select data-theme-choice><option value="system">Системная</option><option value="light">Светлая</option><option value="dark">Тёмная</option></select>';
      document.querySelector('.brand')?.after(label);
      choice = label.querySelector('select');
    }
    if (!choice) return;
    choice.value = mode;
    choice.addEventListener('change', () => {
      mode = choice.value;
      apply();
      try { localStorage.setItem(key, mode); } catch { /* Optional persistence. */ }
    });
  });
})();
