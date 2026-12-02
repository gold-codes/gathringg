// Shared visitor-only rendering and answer collection; contains no host access.
const VisitorShared = (() => {
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) =>
    ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'})[c]);
  function input(f, descriptionId) {
    const required = f.required ? 'required' : '';
    const described = descriptionId ? `aria-describedby="${descriptionId}"` : '';
    if (f.type === 'textarea')
      return `<textarea name="${esc(f.id)}" aria-label="${esc(f.label)}" maxlength="2000" ${described} ${required}></textarea>`;
    if (f.type === 'dropdown')
      return `<select name="${esc(f.id)}" aria-label="${esc(f.label)}" ${described} ${required}><option value="">Select an option</option>${f.options.map(o => `<option>${esc(o)}</option>`).join('')}</select>`;
    if (f.type === 'radio')
      return f.options.map(o => `<label class="option"><input type="radio" name="${esc(f.id)}" value="${esc(o)}" ${described} ${required}> ${esc(o)}</label>`).join('');
    return `<input name="${esc(f.id)}" aria-label="${esc(f.label)}" type="${esc(f.type)}" ${f.type === 'number' ? 'step="any"' : ''} ${described} ${required}>`;
  }
  function registration(fields, shell) {
    const hostShell = shell === 'host';
    return `<h2>Registration</h2>${hostShell ? '<p class="muted">Please complete the details below.</p>' : ''}<form id="register">${fields.map((f, i) => { const id = f.description ? `registration-description-${i}` : ''; return `<fieldset${hostShell ? ' class="field"' : ''}><legend>${esc(f.label)} ${hostShell ? (f.required ? '<span>*</span>' : '<small>Optional</small>') : (f.required ? '*' : '(optional)')}</legend>${id ? `<p id="${id}">${esc(f.description)}</p>` : ''}${input(f, id)}</fieldset>`; }).join('')}<button${hostShell ? ' class="primary"' : ''}>${hostShell ? 'Get my ticket →' : 'Get my ticket'}</button></form>`;
  }
  function answers(fields, data) {
    const result = {};
    fields.forEach(f => {
      if (f.type === 'checkbox') result[f.id] = data.has(f.id);
      else if (data.has(f.id) && data.get(f.id) !== '') result[f.id] = data.get(f.id);
    });
    return result;
  }
  function registrationAnswers(session, data) {
    const result = answers(session.fields, data);
    if (session.id) result.__gathringg_session_precondition__ = {name: session.name, created: session.created, id: session.id};
    return result;
  }
  function ticket(ticket, status, shell) {
    const position = status.position ? ' · Position ' + esc(status.position) : '';
    const desk = status.desk_name ? esc(status.desk_name) : '';
    const instructions = {
      waiting: 'Please wait until you are called.',
      called: desk ? `Please proceed to ${desk}.` : 'Please proceed as directed by staff.',
      in_service: 'Your service is in progress.',
      completed: 'Your visit is complete.',
    };
    const instruction = Object.hasOwn(instructions, status.status) ? instructions[status.status] : '';
    const content = `${esc(status.status)}${position}${desk ? ` · Desk: ${desk}` : ''}`;
    return `<h2>Your ticket</h2><p>Keep this page or QR code to check your status.</p><img class="qr" alt="Ticket QR code" src="/api/ticket/${encodeURIComponent(ticket)}/qr"><p class="ticket">${esc(ticket)}</p>${shell === 'host' ? `<div class="status">${content}</div>` : `<p>${content}</p>`}${instruction ? `<p>${instruction}</p>` : ''}<button id="refresh">Refresh status</button>`;
  }
  const sessionChangedMessage = 'The session has changed. Copy your answers before you refresh to load the current form; your answers will be lost when you refresh.';
  return { registration, answers, registrationAnswers, ticket, sessionChangedMessage };
})();
