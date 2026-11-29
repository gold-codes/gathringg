const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(path, options = {}) {
  const r = await fetch(path, options);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'Check the form and try again.');
  return data;
}
function input(f) {
  const req = f.required ? 'required' : '';
  if (f.type === 'dropdown') return `<select name="${esc(f.id)}" aria-label="${esc(f.label)}" ${req}><option value="">Select an option</option>${f.options.map(o => `<option>${esc(o)}</option>`).join('')}</select>`;
  if (f.type === 'radio') return f.options.map(o => `<label class="option"><input type="radio" name="${esc(f.id)}" value="${esc(o)}" ${req}> ${esc(o)}</label>`).join('');
  return `<input name="${esc(f.id)}" aria-label="${esc(f.label)}" type="${esc(f.type)}" ${req}>`;
}
async function showTicket(ticket) {
  try {
    const s = await api('/api/ticket/' + encodeURIComponent(ticket));
    $('#title').textContent = 'Your ticket';
    $('#card').innerHTML = `<h2>Your ticket</h2><p>Keep this page or QR code to check your status.</p><img class="qr" alt="Ticket QR code" src="/api/ticket/${encodeURIComponent(ticket)}/qr"><p class="ticket">${esc(ticket)}</p><p>${esc(s.status)}${s.position ? ' · Position ' + s.position : ''}</p><button id="refresh">Refresh status</button>`;
    $('#refresh').onclick = () => showTicket(ticket);
  } catch (e) { $('#card').textContent = e.message; }
}
async function start() {
  const ticket = new URLSearchParams(location.search).get('ticket');
  if (ticket) return showTicket(ticket);
  const session = await api('/api/session');
  if (!session) { $('#card').textContent = 'No active session.'; return; }
  $('#title').textContent = session.name;
  if (!session.accepting) { $('#card').textContent = 'Registration is currently closed.'; return; }
  $('#card').innerHTML = `<h2>Registration</h2><form id="register">${session.fields.map(f => `<fieldset><legend>${esc(f.label)} ${f.required ? '*' : '(optional)'}</legend>${input(f)}</fieldset>`).join('')}<button>Get my ticket</button></form>`;
  $('#register').onsubmit = async e => {
    e.preventDefault();
    const data = new FormData(e.target), answers = {};
    session.fields.forEach(f => { if (f.type === 'checkbox') answers[f.id] = data.has(f.id); else if (data.has(f.id) && data.get(f.id) !== '') answers[f.id] = data.get(f.id); });
    try {
      const result = await api('/api/register', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({answers})});
      history.replaceState(null, '', '/?ticket=' + encodeURIComponent(result.ticket));
      await showTicket(result.ticket);
    } catch (error) { $('#notice').textContent = error.message; }
  };
}
start().catch(e => { $('#card').textContent = e.message; });
setInterval(() => { const ticket = new URLSearchParams(location.search).get('ticket'); if (ticket && !document.hidden) showTicket(ticket); }, 5000);
