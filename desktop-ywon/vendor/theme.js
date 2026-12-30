// Тема окон Ywon (светлая / тёмная / как в системе). Подключается обычным скриптом до основного: тема ставится до
// первой отрисовки, без вспышки. Выбор хранится в настройках (settings.theme); панель кладёт его копию в localStorage,
// а остальные окна того же источника (ywon://app) узнают о смене через событие storage.
(function () {
  var KEY = 'ywon.theme';
  var media = window.matchMedia('(prefers-color-scheme: light)');
  function read() { try { return localStorage.getItem(KEY) || 'dark'; } catch (e) { return 'dark'; } }
  function apply(pref) {
    var t = pref === 'system' ? (media.matches ? 'light' : 'dark') : pref === 'light' ? 'light' : 'dark';
    document.documentElement.dataset.theme = t;
  }
  apply(read());
  window.addEventListener('storage', function (e) { if (e.key === KEY) apply(read()); });
  media.addEventListener('change', function () { apply(read()); });
  window.ywonTheme = {
    set: function (pref) { try { localStorage.setItem(KEY, pref); } catch (e) { /* без хранилища — только это окно */ } apply(pref); },
    get: read,
  };
})();
