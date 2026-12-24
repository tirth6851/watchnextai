// Supabase configuration
const SUPABASE_URL = 'https://lqlqurgthkdknxwwgygx.supabase.co';
const SUPABASE_ANON_KEY = 'sb_publishable_M327T9xB7uaQFaNUZtJkRw_VmGK3L7n';

// Initialize Supabase client — defensive in case CDN hasn't loaded yet
if (typeof window.supabase === 'undefined') {
    console.error('Supabase SDK not loaded. Auth features will be unavailable.');
}
const ACCOUNTS_UNAVAILABLE = 'Accounts and lists are unavailable right now. Please try again later.';

// True when the last attempt to reach Supabase failed, so pages can say so instead of
// showing "sign in" or an empty list.
let accountsDown = !window.supabase;

// Give up on a request after 8s; the SDK itself never does.
async function _fetchWithTimeout(input, init = {}) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 8000);
    init.signal?.addEventListener('abort', () => controller.abort());
    try {
        const response = await fetch(input, { ...init, signal: controller.signal });
        accountsDown = response.status >= 500;
        return response;
    } catch (e) {
        accountsDown = true;
        throw e;
    } finally {
        clearTimeout(timer);
    }
}

const supabase = window.supabase
    ? window.supabase.createClient(SUPABASE_URL, SUPABASE_ANON_KEY, { global: { fetch: _fetchWithTimeout } })
    : null;

// Network failures surface as "Failed to fetch", "Load failed", "AbortError: …" and so on.
function _friendlyError(error) {
    const message = error?.message || '';
    return !message || accountsDown || /fetch|network|load failed|abort|timed? ?out/i.test(message)
        ? ACCOUNTS_UNAVAILABLE
        : message;
}

// The signed claims inside the session's access token; {} if unreadable.
function _claims(session) {
    try {
        return JSON.parse(atob(session.access_token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')));
    } catch {
        return {};
    }
}

// True when this session was opened with a code or link sent to the account's email.
const EMAIL_PROOF = ['otp', 'magiclink', 'recovery', 'email/signup'];
function provedEmail(session) {
    return (_claims(session).amr || []).some((entry) => EMAIL_PROOF.includes(entry.method));
}

// Whether the account asked for email codes: true, false, or null when it cannot be read
// (the table is missing or Supabase is down). The database enforces the rule itself.
async function emailCodesOn(session) {
    try {
        const { data, error } = await supabase.from('email_2fa').select('user_id').eq('user_id', session.user.id);
        return error ? null : data.length > 0;
    } catch {
        return null;
    }
}

// True when the account asked for email codes and this session has not entered one. Makes a
// request, so never await it directly inside an auth callback.
async function needsEmailCode(session) {
    if (!session || provedEmail(session)) return false;
    return !!(await emailCodesOn(session));
}
// Set by checkAuth, so the sign-in modal can ask for the code.
let mfaPending = false;

// Check if user is logged in. Refreshing an expired session retries for up to 30s when
// Supabase is unreachable, so stop waiting after 4s and treat the visitor as signed out.
// Which buttons show: saving and rating need an account (style.css). Neither shows until known.
function showForAccount(signedIn) {
    if (typeof document === 'undefined') return;
    const signedInNow = signedIn && !document.body?.classList.contains('wn-member');
    document.body?.classList.toggle('wn-member', signedIn);
    document.body?.classList.toggle('wn-guest', !signedIn);
    if (signedInNow) document.dispatchEvent?.(new Event('wn-signed-in'));
}

async function checkAuth() {
    if (!supabase) { showForAccount(false); return null; }
    let timer, late = false;
    const timeout = new Promise((resolve) => {
        timer = setTimeout(() => { accountsDown = true; late = true; resolve(null); }, 4000);
    });
    try {
        const answer = supabase.auth.getSession().then(({ data }) => data?.session || null);
        // A slow answer still counts: bring the signed-in buttons back when it arrives.
        answer.then(async (s) => {
            if (!late || !s || await needsEmailCode(s)) return;
            accountsDown = false;
            showForAccount(true);
        }).catch(() => {});
        const session = await Promise.race([answer, timeout]);
        // A password alone does not sign in an account that has email codes on.
        mfaPending = await needsEmailCode(session);
        showForAccount(!!session && !mfaPending);
        return mfaPending ? null : session;
    } catch {
        showForAccount(false);
        return null;
    } finally {
        clearTimeout(timer);
    }
}

// Sign up new user
async function signUp(email, password, displayName) {
    const opts = {
        email,
        password,
        options: {
            emailRedirectTo: window.location.origin + '/onboarding'
        }
    };
    if (displayName) opts.options.data = { full_name: displayName };
    const { data, error } = await supabase.auth.signUp(opts);

    if (error) {
        console.error('Sign up error:', error);
        // Supabase returns user_already_exists when email confirmation is off
        if (error.code === 'user_already_exists' || error.message?.toLowerCase().includes('already registered')) {
            return { success: false, error: 'This email is already registered. Please sign in instead.' };
        }
        return { success: false, error: _friendlyError(error) };
    }

    // Empty identities = email already registered (Supabase behaviour when email confirmation is on)
    if (!data.user || data.user?.identities?.length === 0) {
        return { success: false, error: 'This email is already registered. Please sign in instead.' };
    }

    return { success: true, user: data.user, session: data.session };
}

// Sign in user
async function signIn(email, password) {
    const { data, error } = await supabase.auth.signInWithPassword({
        email: email,
        password: password,
    });

    if (error) {
        console.error('Sign in error:', error);
        return { success: false, error: _friendlyError(error) };
    }
    
    return { success: true, user: data.user };
}

// Sign in with Google (OAuth)
async function signInWithGoogle() {
    // This navigates to Supabase, which would strand the visitor on a browser error page
    // while it is down. Any answer at all (even an opaque one) means it is reachable.
    try {
        await _fetchWithTimeout(`${SUPABASE_URL}/auth/v1/health`, { mode: 'no-cors' });
    } catch {
        return { success: false, error: ACCOUNTS_UNAVAILABLE };
    }
    const { error } = await supabase.auth.signInWithOAuth({
        provider: 'google',
        options: { redirectTo: window.location.origin + '/onboarding' }
    });
    if (error) return { success: false, error: _friendlyError(error) };
    return { success: true }; // browser will redirect — this rarely returns
}

// Send password-reset email
async function forgotPassword(email) {
    const { error } = await supabase.auth.resetPasswordForEmail(email, {
        redirectTo: window.location.origin
    });
    if (error) return { success: false, error: _friendlyError(error) };
    return { success: true };
}

// Set a new password (called after PASSWORD_RECOVERY event or OTP recovery)
async function updatePassword(newPassword) {
    const { error } = await supabase.auth.updateUser({ password: newPassword });
    if (error) return { success: false, error: _friendlyError(error) };
    return { success: true };
}

// Verify a 6-digit OTP (type: 'signup' | 'recovery' | 'email')
async function verifyOtp(email, token, type) {
    const { data, error } = await supabase.auth.verifyOtp({ email, token, type });
    if (error) return { success: false, error: _friendlyError(error) };
    return { success: true, session: data.session };
}

// ── Email codes ───────────────────────────────────────────────────────────────

// Email a sign-in code to an existing account. Verify it with verifyOtp(email, code, 'email').
async function sendEmailCode(email) {
    const { error } = await supabase.auth.signInWithOtp({ email, options: { shouldCreateUser: false } });
    if (!error) return { success: true };
    const limited = error.status === 429 || /rate limit|security purposes/i.test(error.message || '');
    return { success: false, error: limited ? 'Too many codes were requested. Please wait and try again.' : _friendlyError(error) };
}

async function resendSignupCode(email) {
    const { error } = await supabase.auth.resend({ type: 'signup', email });
    return error ? { success: false, error: _friendlyError(error) } : { success: true };
}

async function setEmailCodes(userId, on) {
    const table = supabase.from('email_2fa');
    const { error } = on ? await table.upsert({ user_id: userId }, { ignoreDuplicates: true })
        : await table.delete().eq('user_id', userId);
    return error ? { success: false, error: _friendlyError(error) } : { success: true };
}

// Sign out user
async function signOut() {
    const { error } = await supabase.auth.signOut();
    
    if (error) {
        console.error('Sign out error:', error);
        return { success: false, error: _friendlyError(error) };
    }
    
    return { success: true };
}

// Ask the server to email the signed-in user (best-effort, silent). It decides whether to.
function _requestEmail(session, path, body) {
    if (!session?.access_token) return;
    fetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${session.access_token}` },
        body: JSON.stringify(body || {})
    })?.catch(() => {});
}
function sendWelcomeEmail(session) {
    _requestEmail(session, '/api/send-welcome-email');
}

// Add to watchlist
async function addToWatchlist(mediaId, mediaType, title, posterPath) {
    const session = await checkAuth();
    if (!session) {
        return { success: false, error: 'Not authenticated' };
    }

    const { data, error } = await supabase
        .from('watchlist')
        .insert({
            user_id: session.user.id,
            media_id: mediaId,
            media_type: mediaType,
            title: title,
            poster_path: posterPath
        });

    if (error) {
        console.error('Add to watchlist error:', error);
        return { success: false, error: _friendlyError(error) };
    }

    // A reminder, for users who turned emails on
    _requestEmail(session, '/api/schedule-checkin-email', { media_id: Number(mediaId), media_type: mediaType });

    return { success: true };
}

// Remove from watchlist
async function removeFromWatchlist(mediaId) {
    const session = await checkAuth();
    if (!session) {
        return { success: false, error: 'Not authenticated' };
    }
    
    const { error } = await supabase
        .from('watchlist')
        .delete()
        .eq('user_id', session.user.id)
        .eq('media_id', mediaId);
    
    if (error) {
        console.error('Remove from watchlist error:', error);
        return { success: false, error: _friendlyError(error) };
    }
    
    return { success: true };
}

// Get user watchlist
async function getWatchlist() {
    const session = await checkAuth();
    if (!session) {
        return { success: false, error: 'Not authenticated' };
    }
    
    const { data, error } = await supabase
        .from('watchlist')
        .select('*')
        .eq('user_id', session.user.id)
        .neq('media_type', 'anime'); // anime was removed; old rows are kept but not shown
    
    if (error) {
        console.error('Get watchlist error:', error);
        return { success: false, error: _friendlyError(error) };
    }
    
    return { success: true, data: data };
}

// Mark as watched
async function markAsWatched(mediaId, mediaType, title, rating, posterPath) {
    const session = await checkAuth();
    if (!session) {
        return { success: false, error: 'Not authenticated' };
    }

    const { error } = await supabase
        .from('watched')
        .upsert({
            user_id: session.user.id,
            media_id: mediaId,
            media_type: mediaType,
            title: title,
            poster_path: posterPath || null,
            rating: rating
        }, { onConflict: 'user_id,media_id,media_type' });

    if (error) {
        console.error('Mark as watched error:', error);
        return { success: false, error: _friendlyError(error) };
    }

    return { success: true };
}

// Remove from watched
async function removeFromWatched(mediaId) {
    const session = await checkAuth();
    if (!session) {
        return { success: false, error: 'Not authenticated' };
    }

    const { error } = await supabase
        .from('watched')
        .delete()
        .eq('user_id', session.user.id)
        .eq('media_id', mediaId);

    if (error) {
        console.error('Remove from watched error:', error);
        return { success: false, error: _friendlyError(error) };
    }

    return { success: true };
}

// Get watched list
async function getWatched() {
    const session = await checkAuth();
    if (!session) {
        return { success: false, error: 'Not authenticated' };
    }

    const { data, error } = await supabase
        .from('watched')
        .select('*')
        .eq('user_id', session.user.id)
        .neq('media_type', 'anime') // anime was removed; old rows are kept but not shown
        .order('created_at', { ascending: false });

    if (error) {
        console.error('Get watched error:', error);
        return { success: false, error: _friendlyError(error) };
    }

    return { success: true, data: data };
}

// ── Watching (currently watching with episode progress) ──────────────────────

async function markAsWatching(mediaId, mediaType, title, posterPath, season, episode, rating) {
    const session = await checkAuth();
    if (!session) return { success: false, error: 'Not authenticated' };

    const { error } = await supabase
        .from('watching')
        .upsert({
            user_id: session.user.id,
            media_id: mediaId,
            media_type: mediaType,
            title: title,
            poster_path: posterPath || null,
            current_season: season || 1,
            current_episode: episode || 1,
            rating: rating || null
        }, { onConflict: 'user_id,media_id,media_type' });

    if (error) {
        console.error('Mark as watching error:', error);
        return { success: false, error: _friendlyError(error) };
    }
    return { success: true };
}

async function removeFromWatching(mediaId) {
    const session = await checkAuth();
    if (!session) return { success: false, error: 'Not authenticated' };

    const { error } = await supabase
        .from('watching')
        .delete()
        .eq('user_id', session.user.id)
        .eq('media_id', mediaId);

    if (error) {
        console.error('Remove from watching error:', error);
        return { success: false, error: _friendlyError(error) };
    }
    return { success: true };
}

async function getWatching() {
    const session = await checkAuth();
    if (!session) return { success: false, error: 'Not authenticated' };

    const { data, error } = await supabase
        .from('watching')
        .select('*')
        .eq('user_id', session.user.id)
        .neq('media_type', 'anime'); // anime was removed; old rows are kept but not shown

    if (error) {
        console.error('Get watching error:', error);
        return { success: false, error: _friendlyError(error) };
    }
    return { success: true, data: data };
}

// Without the SDK, or if it throws, every call above reports failure instead of crashing.
function _guarded(fn) {
    return async (...args) => {
        if (!supabase) return { success: false, error: ACCOUNTS_UNAVAILABLE };
        try {
            return await fn(...args);
        } catch (e) {
            console.error(`${fn.name} failed:`, e);
            return { success: false, error: _friendlyError(e) };
        }
    };
}
signUp = _guarded(signUp);
signIn = _guarded(signIn);
signInWithGoogle = _guarded(signInWithGoogle);
forgotPassword = _guarded(forgotPassword);
updatePassword = _guarded(updatePassword);
verifyOtp = _guarded(verifyOtp);
sendEmailCode = _guarded(sendEmailCode);
resendSignupCode = _guarded(resendSignupCode);
setEmailCodes = _guarded(setEmailCodes);
signOut = _guarded(signOut);
addToWatchlist = _guarded(addToWatchlist);
removeFromWatchlist = _guarded(removeFromWatchlist);
getWatchlist = _guarded(getWatchlist);
markAsWatched = _guarded(markAsWatched);
removeFromWatched = _guarded(removeFromWatched);
getWatched = _guarded(getWatched);
markAsWatching = _guarded(markAsWatching);
removeFromWatching = _guarded(removeFromWatching);
getWatching = _guarded(getWatching);
