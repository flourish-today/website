for (const b of document.querySelectorAll('[data-copy]')) {
  b.hidden = false;
  b.addEventListener('click', async () => {
    const el = document.getElementById(b.dataset.copy);
    const text = el.textContent.trim();
    try { await navigator.clipboard.writeText(text); }
    catch { const r = document.createRange(); r.selectNodeContents(el); const s = getSelection(); s.removeAllRanges(); s.addRange(r); document.execCommand('copy'); s.removeAllRanges(); }
    b.classList.add('ok'); b.setAttribute('aria-label', 'Copied');
    setTimeout(() => { b.classList.remove('ok'); b.setAttribute('aria-label', 'Copy'); }, 1600);
  });
}
// A tap, or pointing at the bee with a mouse, shows its buzz for a moment; moving the mouse on the bee shows it again
const canHover = matchMedia('(hover: hover)');
for (const b of document.querySelectorAll('.buzz')) {
  b.classList.add('live');
  const say = () => {
    b.classList.add('say');
    clearTimeout(b.t); b.t = setTimeout(() => b.classList.remove('say'), 1400);
  };
  // A click plays the coming in again, even while it shows: hide it at once, then let it come in
  b.addEventListener('click', () => {
    const z = b.querySelector('.bzz');
    z.style.transition = 'none';
    b.classList.remove('say');
    void z.offsetWidth;
    z.style.transition = '';
    say();
  });
  b.addEventListener('mousemove', () => { if (canHover.matches) say(); });
}

// FAQ: a link to a question opens it
const openAsked = () => {
  const el = location.hash && document.getElementById(decodeURIComponent(location.hash.slice(1)));
  if (el && el.tagName === 'DETAILS') { el.open = true; el.scrollIntoView(); }
};
openAsked();
addEventListener('hashchange', openAsked);

// Language menu: a tap outside it or Escape closes it
const langs = document.querySelector('.langs');
if (langs) {
  addEventListener('click', (e) => { if (langs.open && !langs.contains(e.target)) langs.open = false; });
  addEventListener('keydown', (e) => { if (e.key === 'Escape' && langs.open) { langs.open = false; langs.querySelector('summary').focus(); } });
}

// The privacy policy's button switches analytics off in this browser, with Umami's own setting
const optout = document.getElementById('optout');
if (optout) {
  const key = 'umami.disabled';
  // The page holds both wordings, so each language's page shows its own
  const [turnOff, turnOn] = optout.children;
  const state = document.getElementById('optout-state');
  const show = () => {
    const off = Boolean(localStorage.getItem(key));
    turnOff.hidden = off;
    turnOn.hidden = !off;
    state.hidden = !off;
  };
  optout.hidden = false;
  optout.addEventListener('click', () => {
    if (localStorage.getItem(key)) localStorage.removeItem(key); else localStorage.setItem(key, '1');
    show();
  });
  show();
}
