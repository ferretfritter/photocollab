// Dark or light, set before the page is drawn. It follows the system unless the button chose the other one.
const systemDark = matchMedia('(prefers-color-scheme: dark)');

function applyTheme() {
  const theme = localStorage.getItem('theme') ?? (systemDark.matches ? 'dark' : 'light');
  document.documentElement.dataset.theme = theme;
  document.querySelector('meta[name=theme-color]').content = theme === 'dark' ? '#1e1f22' : '#ffffff';
  for (const button of document.querySelectorAll('.theme')) button.textContent = theme === 'dark' ? 'Light mode' : 'Dark mode';
}

function switchTheme() {
  const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  if (next === (systemDark.matches ? 'dark' : 'light')) localStorage.removeItem('theme'); else localStorage.setItem('theme', next);
  applyTheme();
}

systemDark.addEventListener('change', applyTheme);
applyTheme();
