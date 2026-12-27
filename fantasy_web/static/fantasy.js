// Les décisions et les échéances restent vérifiées côté serveur.
document.querySelector('[data-back]')?.addEventListener('click', () => history.back());
const clock = document.querySelector('[data-deadline]');
const refresh = Number(document.querySelector('[data-refresh]')?.dataset.refresh);
let edited = false;
document.addEventListener('input', () => { edited = true; });
function reloadIdle() {
  if (!edited && !document.hidden && !document.activeElement?.matches('input,select,button')) {
    location.reload();
  }
}
if (refresh) setInterval(reloadIdle, refresh * 1000);
if (clock) {
  function tick() {
    const left = Math.ceil(Number(clock.dataset.deadline) - Date.now() / 1000);
    clock.textContent = left > 0 ? Math.floor(left / 60) + ' min ' + String(left % 60).padStart(2, '0') + ' s' : 'Temps écoulé';
    if (left < -3 && left % 8 === 0 && !refresh) reloadIdle();
  }
  tick();
  setInterval(tick, 1000);
}
