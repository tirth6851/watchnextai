// Profile: delete your own account. Renders into <div id="deleteCard"></div> when signed in.
(function () {
  const card = document.getElementById('deleteCard');
  if (!card || typeof supabase === 'undefined' || !supabase) return;

  async function load() {
    const session = await checkAuth().catch(() => null);
    if (!session) { card.innerHTML = ''; return; }
    if (card.innerHTML) return;   // do not wipe what is being typed
    card.innerHTML = `
      <details style="background:var(--card);border:1px solid var(--border);padding:1.25rem 1.5rem;margin-top:1rem;">
        <summary style="font-weight:600;cursor:pointer;">Delete account</summary>
        <p style="font-size:.85rem;color:var(--fg-muted,#94a3b8);">This permanently removes your account, lists, ratings, comments and email settings. It cannot be undone.</p>
        <label for="deleteConfirm" style="display:block;font-size:.85rem;margin-bottom:.3rem;">Type DELETE to confirm</label>
        <input id="deleteConfirm" autocomplete="off" class="pill-btn" style="max-width:12rem;">
        <button type="button" id="deleteAccount" class="pill-btn" disabled>Delete my account</button>
        <p id="deleteStatus" role="status" style="font-size:.82rem;margin:.6rem 0 0;"></p>
      </details>`;
    const input = card.querySelector('#deleteConfirm');
    const button = card.querySelector('#deleteAccount');
    const status = card.querySelector('#deleteStatus');
    input.addEventListener('input', () => { button.disabled = input.value !== 'DELETE'; });
    button.addEventListener('click', async () => {
      button.disabled = true;
      status.textContent = 'Deleting\u2026';
      try {
        const current = await checkAuth();
        const response = await fetch('/api/account', {
          method: 'DELETE',
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${current.access_token}` },
          body: JSON.stringify({ confirm: input.value }),
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(result.error || 'Could not delete your account.');
        await supabase.auth.signOut({ scope: 'local' }).catch(() => {});
        window.location.assign('/');
      } catch (error) {
        status.textContent = error.message;
        button.disabled = false;
      }
    });
  }

  supabase.auth.onAuthStateChange(() => setTimeout(load, 0));
  load();
})();
