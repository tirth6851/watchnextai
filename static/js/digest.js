// Profile opt-in for recommendation emails. Renders into <div id="digestCard"></div> and stays
// empty when signed out, or when the digest_prefs table cannot be read.
(function () {
  const card = document.getElementById('digestCard');
  if (!card || typeof supabase === 'undefined' || !supabase) return;

  let latest = 0; // ignore the answer to an older load

  async function load() {
    const run = ++latest;
    let session = null;
    let row = null;
    try {
      session = await checkAuth();
      if (session) {
        const { data, error } = await supabase
          .from('digest_prefs').select('frequency').eq('user_id', session.user.id);
        if (error) session = null;
        else row = data[0] || null;
      }
    } catch {
      session = null;
    }
    if (run !== latest) return;
    if (session) render(session.user.id, row ? row.frequency : 'off');
    else card.innerHTML = '';
  }

  function render(userId, current) {
    card.innerHTML = `
      <div style="background:var(--card);border:1px solid var(--border);padding:1.25rem 1.5rem;margin-top:1rem;">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:1rem;flex-wrap:wrap;">
          <div style="flex:1;min-width:14rem;">
            <label for="digestFrequency" style="display:block;font-weight:600;margin-bottom:.2rem;">Recommendation emails</label>
            <div style="font-size:.85rem;color:var(--fg-muted,#94a3b8);">Up to 3 films or series picked from your watchlist and watch history, plus an occasional reminder about a title you saved. Every email has an unsubscribe link.</div>
          </div>
          <select id="digestFrequency" class="pill-btn">
            <option value="off">Off</option>
            <option value="weekly">Weekly</option>
            <option value="biweekly">Every two weeks</option>
          </select>
        </div>
        <p id="digestStatus" role="status" style="font-size:.82rem;margin:.6rem 0 0;"></p>
      </div>`;
    const select = card.querySelector('select');
    const status = card.querySelector('#digestStatus');
    for (const option of select.options) option.style.color = '#000';
    for (const option of select.options) option.style.background = '#fff';
    select.value = current;

    select.addEventListener('change', async () => {
      const choice = select.value;
      select.disabled = true;
      status.textContent = 'Saving…';
      let failed = true;
      try {
        const table = supabase.from('digest_prefs');
        const { error } = choice === 'off'
          ? await table.delete().eq('user_id', userId)
          : await table.upsert({ user_id: userId, frequency: choice }, { onConflict: 'user_id' });
        failed = !!error;
      } catch {
        failed = true;
      }
      select.disabled = false;
      if (failed) {
        select.value = current;
        status.textContent = 'That could not be saved. Please try again.';
      } else {
        current = choice;
        status.textContent = choice === 'off' ? 'Recommendation emails are off.' : 'Saved.';
      }
    });
  }

  // Supabase must not be called from inside the callback itself, hence the timeout.
  supabase.auth.onAuthStateChange((event) => {
    if (['INITIAL_SESSION', 'SIGNED_IN', 'SIGNED_OUT'].includes(event)) setTimeout(load, 0);
  });
})();
