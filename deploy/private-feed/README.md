# Private feed deployment
This fork's minimal, read-only search uses the public Himalayas API with an India filter. It does not run the stock crawler, accept uploads, collect contact details, or submit applications. It displays source credit and uses the feed's application links. The default checkout upstream is unchanged.

## Configure Google login
1. In [Google Auth Platform](https://console.cloud.google.com/auth/clients), register a separate Web application OAuth client. The authorized redirect URI is exactly `https://YOUR_JOBS_HOST/oauth2/callback`. Configure the consent screen as appropriate; for a project in Testing, add the owner's Google account as a test user.
2. Copy `auth.env.example` to `auth.env` with permissions 0600. Fill in the Google client ID and secret directly on the host. Generate the cookie secret independently, for example with `openssl rand -base64 32`. Do not copy either secret into Git or chat.
3. Create `owner/allowed-emails` with the single Google email address allowed to sign in (one per line). Keep the host-side directory private while allowing the container's non-root account read access to the bind mount. No wildcard domains and no public registration.
4. Attach Caddy to the dedicated, internal Docker network `jobs-access`. This configuration does not publish either service port to the host. Run `docker compose config --quiet` and build/start the two services. The feed is reachable only on its private backend/egress networks, not the Caddy network.
5. Keep the old route active while checking the new proxy. Once it boots, back up the old Caddy drop-in and use the provided `Caddyfile.example` (replace the hostname). Validate Caddy's complete configuration before gracefully reloading. Verify anonymous search gives only the sign-in page, an allowed Google account can sign in and search, sign-out clears the site session, and an unlisted Google account is denied. Roll back to the old drop-in if any check fails. Shut down the old feed only after cutover succeeds.

## Local checks
Run `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v` here. Tests use fixtures and don't call Google or the live feed.
