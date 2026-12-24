# Sign-up and password emails

Supabase's built-in sender only delivers to your project's team members, so real users need
your own SMTP server. It works on the free plan.

1. Supabase dashboard → Authentication → Emails → SMTP Settings. Enter your SMTP host, port,
   user and password, and set the sender name to `WatchNextAI`. Recipients see the sender
   address, so a dedicated mailbox is better than a personal one.
2. Authentication → Emails → Templates. Paste each file and set its subject:
   - Confirm signup, `confirm-signup.html`: `Your WatchNextAI code`
   - Reset password, `reset-password.html`: `Reset your WatchNextAI password`
   - Magic link or OTP, `magic-link.html` (the sign-in code): `Your WatchNextAI sign-in code`
