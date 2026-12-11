# Reverse proxy and login

For shared or remote access, you can authenticate users in either of two ways:

1. **Built-in OpenID Connect (OIDC)** — works directly with **Pocket ID**, Authentik, Authelia (OIDC), or Keycloak on a single hostname, with optional tiered **Access Groups** to limit readers to specific editions, book types, tags, or books.
2. **Reverse-proxy forward auth** — put [`docker-compose.yml`](../../docker-compose.yml) behind a reverse proxy with Authelia or TinyAuth sending `Remote-User` / `Remote-Email` headers.

← [Back to README](../../README.md) · [Docker hosting](docker.md) · [Configuration reference](configuration.md)

## Built-in OIDC (Pocket ID and other providers)

1. In Pocket ID (or your OIDC provider), create an OIDC client with callback URL:
   ```text
   https://dnd.example.com/auth/oidc/callback
   ```
   Leave **Public Client** off (use a client secret) and keep **PKCE** enabled; **Skip Consent Screen** can be enabled for a smoother first-party login.

   ![Pocket ID OIDC client configuration showing the Client ID, OIDC Discovery URL, Client Launch URL, and /auth/oidc/callback redirect URL](../media/pocketid-oidc-client.png)

   ![Pocket ID OIDC client security settings with PKCE and Skip Consent Screen enabled and Public Client disabled](../media/pocketid-oidc-security.png)

2. Set these variables in `.env` (see [Configuration reference](configuration.md) for all options):
   ```env
   DND_TRACKER_OIDC_ISSUER=https://id.example.com
   DND_TRACKER_OIDC_CLIENT_ID=your-client-id
   DND_TRACKER_OIDC_CLIENT_SECRET=your-client-secret
   DND_TRACKER_PUBLIC_URL=https://dnd.example.com
   DND_TRACKER_OIDC_PROVIDER_NAME=Pocket ID
   DND_TRACKER_ADMINS=you@example.com
   ```
3. Pick how anonymous visitors and new users are treated:
   - **Private (login required for everyone):** `DND_TRACKER_ANONYMOUS_ACCESS=none` (default when OIDC is enabled). Unauthenticated visitors see a Sign in screen.
   - **Public read-only + OIDC login for admins/readers on one hostname:** `DND_TRACKER_ANONYMOUS_ACCESS=readonly`. Visitors browse read-only without logging in, and admins or scoped readers click **Sign in** in the top bar.
   - **New signed-in users:** `DND_TRACKER_DEFAULT_USER_ACCESS=none` (default — users wait for an admin to assign an Access Group) or `readonly` (full read-only library immediately).

### Access Groups and scoped readers

You can limit different groups of users (for example, your 5e players vs. an AD&D 2e group) to specific editions, book types, tags, settings, series, or individual books.

#### Example: scoping groups with Pocket ID

1. **Create user groups in Pocket ID** (for example `admins`, `family`, `friends`, or `dnd-5e-players`) and add your users to them.
   - Pocket ID sends the group's **Name** column (e.g. `family`, `friends`) in the `groups` claim—not the **Friendly Name** column.
   - No extra scope config is needed: by default `DND_TRACKER_OIDC_SCOPES` requests `openid profile email groups`, and the app reads the `groups` claim from both the ID token and Pocket ID's `userinfo` endpoint.

   ![Pocket ID Manage User Groups screen listing Friendly Name and Name columns for admins, family, and friends](../media/pocketid-user-groups.png)

2. **Keep `DND_TRACKER_DEFAULT_USER_ACCESS=none`** (the default when OIDC is enabled).
   - That way, signed-in users only see what their matched Access Groups allow—anyone without a matching group sees a "pending approval" screen instead of falling back to the entire library.
3. **Create matching Access Groups in the app:** Sign in as an admin (`DND_TRACKER_ADMINS`), click **Access** in the top bar, and click **+ New group**:
   - **Group name:** Display label in the app (e.g. `5e Players`).
   - **Role:** **Reader (view only)** (with an optional **Allow opening & searching PDFs** toggle) or **Admin (full edit)**. You can also grant full admin access via `DND_TRACKER_OIDC_ADMIN_GROUPS`.
   - **OIDC / Pocket ID group name:** The exact **Name** from Pocket ID (e.g. `friends` or `dnd-5e-players`). Matching is case-insensitive.
   - **Category filters:** Check the **Editions**, **Book types**, **Tags**, **Settings**, and **Series** this group should see (or check **Allow all books** to start from the full library and only exclude specific titles).
   - **Explicit book overrides:** Use **Always include** and **Always exclude** to add or hide individual books on top of the category rules.

   ![New access group form in the Access & Users dialog showing Group name, Role, OIDC / Pocket ID group name, PDF and guest toggles, category checklists, and explicit book overrides](../media/access-group-new.png)

#### How rules combine

- **Within a group:** Multiple selections in the *same* category combine with **OR**, while *different* categories combine with **AND**. For example, selecting Edition `5e (2014)` plus Book types `Core Rulebook` and `Supplement` shows only 5e core rulebooks and supplements (hiding `Adventure` spoilers).
- **Overrides win:** **Always include** and **Always exclude** book overrides take precedence over category rules.
- **Multiple groups stack (union):** A user who belongs to both `dnd-5e-players` and a campaign-specific group in Pocket ID sees the combined set of books from all their matched groups (and can open PDFs if any matched group allows it).
- **Anonymous guests:** Mark a reader group as **Apply to anonymous guests** to apply its scope to unauthenticated visitors when `DND_TRACKER_ANONYMOUS_ACCESS=readonly`.

#### Verifying & updating group memberships

- **Check what Pocket ID sent:** After a user signs in once, open **Access → Users** to see the exact `OIDC groups` values received for that user, or assign Access Groups manually without using OIDC groups at all.
- **Group changes are picked up within about an hour:** OIDC groups are read at sign-in and then re-checked with the provider every `DND_TRACKER_SESSION_REVALIDATE_MINUTES` (default 60) while the user has the app open; a user the provider no longer accepts is signed out. This needs a refresh token from the provider. If yours only issues one for the `offline_access` scope, add it to `DND_TRACKER_OIDC_SCOPES` and allow it on the client. Without a refresh token, groups change at the next sign-in: have the user sign out and back in, or click **Sign out** on their entry in **Access → Users**.

![Users tab in the Access & Users dialog showing a signed-in OIDC user, received OIDC groups, role selector, assigned groups, and Sign out button](../media/access-users.png)

## Reverse-proxy forward auth (header-based)

If you prefer not to configure OIDC, the app can read identity headers from a reverse proxy with an authentication layer such as Authelia or TinyAuth.

### What the app needs from your proxy

- **Identity headers.** After login, the proxy sends the user's name or email in a `Remote-User` or `Remote-Email` header. Authelia and TinyAuth use these names. Proxies that use other names, such as Authentik (`X-authentik-username`) or oauth2-proxy (`X-Auth-Request-User`), need to copy the value into `Remote-User`.
- **No forged headers.** The proxy must remove any `Remote-User` or `Remote-Email` header the visitor sends, so nobody can claim to be an editor. The examples below remove them on every hostname, before the login adds its own.
- **The proxy's address.** Set `DND_TRACKER_TRUSTED_PROXIES` to the IP the proxy connects from. The app refuses every other client, so people on your network can't skip the login by using the published port directly.

Only the users listed in `DND_TRACKER_ADMINS` can edit. Anyone else who reaches the app can browse, search, export and open linked PDFs.

## Guests and editors on separate hostnames

A setup that works well for a group uses two hostnames for the same app:

| Hostname | Login | Identity headers | Who it's for |
|---|---|---|---|
| `dnd.example.com` | None | Always removed | Players and guests: read-only browsing, no account needed |
| `dndadmin.example.com` | Required | Set by the login | Editors listed in `DND_TRACKER_ADMINS` |

Both route to the same port, so there is still one database. Visitors to the guest hostname never carry an identity, so they're always read-only. On the editor hostname, anyone who logs in but isn't in `DND_TRACKER_ADMINS` is read-only too.

If you don't want public read-only access, use only the editor hostname.

In the examples, the app runs on a host at `192.168.1.10` with the default port `8765`. Replace the hostnames, the address, and the login service with yours.

### Traefik

With the [file provider](https://doc.traefik.io/traefik/providers/file/), for example in a dynamic configuration file:

```yaml
http:
  middlewares:
    strip-identity-headers:
      headers:
        customRequestHeaders:
          Remote-User: ""    # an empty value removes the header
          Remote-Email: ""
    login:
      forwardAuth:
        # Authelia shown; for TinyAuth use http://tinyauth:3000/api/auth/traefik
        address: http://authelia:9091/api/authz/forward-auth
        trustForwardHeader: true
        authResponseHeaders:
          - Remote-User
          - Remote-Email

  routers:
    dnd:
      rule: Host(`dnd.example.com`)
      entryPoints: [websecure]
      tls:
        certResolver: letsencrypt
      middlewares: [strip-identity-headers]
      service: dnd
    dnd-admin:
      rule: Host(`dndadmin.example.com`)
      entryPoints: [websecure]
      tls:
        certResolver: letsencrypt
      middlewares: [strip-identity-headers, login]
      service: dnd

  services:
    dnd:
      loadBalancer:
        servers:
          - url: http://192.168.1.10:8765
```

Set `DND_TRACKER_TRUSTED_PROXIES` to the IP of the Traefik host.

### Caddy

Caddy normally runs `request_header` after `forward_auth`, which would remove the identity the login just added. The `route` block makes the directives run in the order written.

```caddyfile
dnd.example.com {
	request_header -Remote-User
	request_header -Remote-Email
	reverse_proxy 192.168.1.10:8765
}

dndadmin.example.com {
	route {
		request_header -Remote-User
		request_header -Remote-Email
		# Authelia shown; for TinyAuth use: forward_auth tinyauth:3000 { uri /api/auth/caddy ... }
		forward_auth authelia:9091 {
			uri /api/authz/forward-auth
			copy_headers Remote-User Remote-Email
		}
		reverse_proxy 192.168.1.10:8765
	}
}
```

Set `DND_TRACKER_TRUSTED_PROXIES` to the IP of the Caddy host.

### nginx

nginx rejects request bodies over 1 MB by default. Raise `client_max_body_size` so cover uploads (up to 15 MB) work. An empty `proxy_set_header` value removes the header.

```nginx
# Guests: read-only, no login.
server {
    listen 443 ssl;
    server_name dnd.example.com;
    # ssl_certificate and ssl_certificate_key go here.
    client_max_body_size 16m;

    location / {
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Remote-User "";
        proxy_set_header Remote-Email "";
        proxy_pass http://192.168.1.10:8765;
    }
}

# Editors: login with Authelia.
server {
    listen 443 ssl;
    server_name dndadmin.example.com;
    # ssl_certificate and ssl_certificate_key go here.
    client_max_body_size 16m;

    location / {
        auth_request /internal/authelia/authz;
        auth_request_set $remote_user $upstream_http_remote_user;
        auth_request_set $remote_email $upstream_http_remote_email;
        auth_request_set $redirection_url $upstream_http_location;
        error_page 401 =302 $redirection_url;

        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        # Replaces anything the visitor sent with the identity from the login.
        proxy_set_header Remote-User $remote_user;
        proxy_set_header Remote-Email $remote_email;
        proxy_pass http://192.168.1.10:8765;
    }

    location = /internal/authelia/authz {
        internal;
        proxy_pass http://authelia:9091/api/authz/auth-request;
        proxy_pass_request_body off;
        proxy_set_header Content-Length "";
        proxy_set_header X-Original-Method $request_method;
        proxy_set_header X-Original-URL $scheme://$http_host$request_uri;
        proxy_set_header X-Forwarded-For $remote_addr;
    }
}
```

Set `DND_TRACKER_TRUSTED_PROXIES` to the IP of the nginx host. Nginx Proxy Manager users can paste the `proxy_set_header` lines into a proxy host's **Advanced** tab.

## Check your setup

1. Open the guest hostname. **Add book** and other editing controls should be hidden.
2. Log in on the editor hostname as a user in `DND_TRACKER_ADMINS`. Editing controls should appear.
3. From another machine on your network, open `http://<app host>:8765` directly. The app should answer "Open this app through its public address (behind the login)."
4. Send a forged header to the guest hostname. Editing should still be refused:

   ```sh
   curl -s -H 'Remote-User: you@example.com' https://dnd.example.com/api/meta | grep -o '"can_edit":[a-z]*'
   ```

   This should print `"can_edit":false`.

## Troubleshooting

- **"Open this app through its public address" through the proxy.** The proxy connects from an address that isn't in `DND_TRACKER_TRUSTED_PROXIES`. Run `docker compose logs dnd-tracker` and look at the client address on the refused requests, then add it. If the proxy runs in Docker on the same host, it may connect from a Docker network address rather than the host's LAN address.
- **Logged in but read-only.** The top bar shows your name followed by "(view only)". The name or email the proxy sends doesn't match `DND_TRACKER_ADMINS`; the top bar shows the name the app received. If no name appears at all, the proxy isn't passing the identity headers. Check the spelling, or list both the username and the email.
- **Sign-in fails with "ID token signature check failed" or "Unsupported signing algorithm".** The app checks the ID token against the keys at your provider's `jwks_uri`. Make sure the provider signs ID tokens with RS256, PS256, or ES256 (or their 384/512 variants). As a last resort set `DND_TRACKER_OIDC_VERIFY_SIGNATURE=false`.
- **"This host name isn't allowed for the tracker".** `DND_TRACKER_ALLOWED_HOSTS` is set and doesn't include the name in the address bar (or the name your proxy puts in the `Host` header). Add it, or pass the original host through the proxy.
- **Cover uploads fail with 413.** Raise the proxy's request body limit (`client_max_body_size` in nginx).
- **Large PDFs are slow to open through the proxy.** The app serves PDFs uncompressed with `Accept-Ranges: bytes`, `Content-Length`, `Cache-Control: private, no-cache, no-transform`, and `X-Accel-Buffering: no` so browser PDF viewers can stream only the requested pages. If you enable a compression middleware in Traefik, Caddy, or nginx, make sure `application/pdf` is excluded from gzip/brotli compression — re-compressing PDFs strips `Content-Length` and forces browsers to download the whole file before displaying page 1.
